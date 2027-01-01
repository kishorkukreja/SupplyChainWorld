"""Issue #150: one benchmark episode for each profile on the v0.9 world, through real stock Pi, the real shim and the independent checker and replay,
with a scripted stand-in model at the network edge. No model call, no key, no network. Says nothing about model ability.

Pinned: the profile names and request caps follow the world; the time limit default is the plan's 1,200 s; the folder-name guard refuses before any request.
Rehearsal: both profiles finish an episode, the record is feasible, replays exactly and leaks nothing, and the full profile's first message equals plain Pi's.
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

import support  # noqa: F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
import harness_benchmark_episode as bee  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_managed_episode as hme  # noqa: E402
import harness_benchmark_plan as bp  # noqa: E402
from supplychainworld import world_mcp_v9 as w9  # noqa: E402
from test_harness_model_shim import reply  # noqa: E402
from test_harness_pi_runtime import need_pi  # noqa: E402

FIXTURE = 's09-sudden-5d'
MODEL, PROVIDER = 'nvidia/nemotron-3-ultra-550b-a55b:free', 'openrouter'


def route(profile, edge):
    """The model route for one episode. The full profile also asks the advisor on Sarvam, so it needs a Sarvam stand-in, a key held by Python and a run budget."""
    t, k = {PROVIDER: edge}, {PROVIDER: 'mock-key-held-by-python'}
    if profile == hb.CANDIDATE:
        t['sarvam'], k['sarvam'] = (lambda req: reply('ok', usage={'prompt_tokens': 50, 'completion_tokens': 5})), 'mock-sarvam-key-held-by-python'
        return dict(transports=t, keys=k, allowance_inr=None, budget=bc.RunBudget(100, 160.43))
    return dict(transports=t, keys=k, allowance_inr=1.0)


def advancing_edge(horizon):
    """A mock model that advances the day when asked (the full profile's manager asks per decision; plain Pi is just told to act) and otherwise says done."""
    state = {'n': 0, 'advanced': 0}

    def edge(req):
        state['n'] += 1
        usage = {'prompt_tokens': 5, 'completion_tokens': 1}
        body = json.loads(req['body'])
        last = body['messages'][-1]
        text = last['content'] if isinstance(last['content'], str) else ''.join(c.get('text', '') for c in last['content'])
        if last['role'] == 'user' and text.startswith('Before the first action'):
            return reply(content='Watch the supplier and protect the key order.', usage=usage)
        want = last['role'] == 'tool' or text.startswith('Decision') or text.startswith('The plant is open')
        if want and state['advanced'] < horizon:
            state['advanced'] += 1
            return reply(calls=[{'id': 'a%d' % state['n'], 'type': 'function', 'function': {'name': 'mcp__world__advance_day', 'arguments': '{}'}}], usage=usage)
        return reply(content='done', usage=usage)
    return edge


class Pinned(unittest.TestCase):
    def test_profile_names_follow_the_world(self):
        self.assertEqual((bee.profile_name('pi_bare', 'v0.9'), bee.profile_name('full_v3', 'v0.9')), ('pi_bare_v9', 'full_v3_v9'))
        self.assertEqual((bee.profile_name('pi_bare', 'v0.7'), bee.profile_name('full_v3', 'v0.7')), ('pi_bare', 'full_v1'))
        for bad in (('nope', 'v0.9'), ('pi_bare', 'v0.1'), ('pi_bare_v9', 'v0.9')):
            with self.assertRaises(bc.BareCheckError):
                bee.profile_name(*bad)

    def test_the_two_profiles_differ_in_config_and_the_hashes_are_stable(self):
        a, b = bee.profile_config_hash('pi_bare', 'v0.9'), bee.profile_config_hash('full_v3', 'v0.9')
        self.assertNotEqual(a, b)
        self.assertEqual(a, bee.profile_config_hash('pi_bare', 'v0.9'))
        self.assertEqual(len(a), 64)

    def test_the_request_cap_is_the_plans_and_the_full_profile_gets_more_than_plain_pi(self):
        ids = [f['fixture_id'] for f in w9.load_fixtures_v9()]
        for f in ids:
            plain, full = bee.request_cap('pi_bare', f, 'v0.9', ids), bee.request_cap('full_v3', f, 'v0.9', ids)
            self.assertEqual(plain, bc.REQUESTS_PER_DAY * w9.fixture_by_id(f)['horizon_days'])
            self.assertGreater(full, plain)

    def test_the_default_time_limit_is_the_plans_1200_seconds(self):
        import inspect
        self.assertEqual(inspect.signature(bee.run_profile_episode).parameters['pi_timeout'].default, 1200)
        self.assertEqual(hb.EPISODE_TIMEOUT_S, 1200)

    def test_a_folder_that_names_the_fixture_or_a_model_is_refused_before_any_request(self):
        calls = []
        for name in (FIXTURE, 'nvidia', 'oracle'):
            with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
                bad = Path(root) / name
                bad.mkdir()
                with self.assertRaises(bc.BareCheckError):
                    bee.run_profile_episode('pi_bare', FIXTURE, MODEL, PROVIDER, transports={PROVIDER: lambda r: calls.append(r)}, keys={PROVIDER: 'k'},
                                            workdir=bad, ledger_dir=ledger)
        self.assertEqual(calls, [])

    def test_a_model_outside_the_committed_roster_is_refused(self):
        with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
            with self.assertRaises(bc.BareCheckError):
                bee.run_profile_episode('pi_bare', FIXTURE, 'some/other-model:free', PROVIDER, transports={PROVIDER: lambda r: None}, keys={PROVIDER: 'k'},
                                        workdir=root, ledger_dir=ledger)


class TheLimit(unittest.TestCase):
    def test_the_whole_episode_limit_refuses_every_request_after_it_for_both_profiles_and_is_a_timeout_not_a_harness_loss(self):
        import harness_bare_episode as be
        for profile in hb.PROFILE_ORDER:
            with self.subTest(profile=profile):
                sent = []
                inner = advancing_edge(w9.fixture_by_id(FIXTURE)['horizon_days'])

                def slow(req):
                    sent.append(time.monotonic())
                    time.sleep(0.9)                                          # the whole episode needs about 5 s, over the limit below
                    return inner(req)
                support.fresh_ledger(160.43)
                t0 = time.monotonic()
                with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
                    res = bee.run_profile_episode(profile, FIXTURE, MODEL, PROVIDER, world='v0.9', fixtures=[FIXTURE], workdir=root, ledger_dir=ledger, pi_timeout=2,
                                                  **route(profile, slow))
                self.assertTrue(all(t - t0 < 3.0 for t in sent), sent)         # nothing new went out after the deadline
                self.assertLess(time.monotonic() - t0, 30)
                self.assertTrue(res['stop'].startswith('timed out after 2s'), res['stop'])
                row = be.row_for_decide(res, 1)
                self.assertFalse(row['harness_loss'])
                self.assertFalse(row['provider_loss'])
                self.assertFalse(row['completed'])


class ThePlanCaps(unittest.TestCase):
    def test_the_provider_request_cap_is_sized_from_the_plan_so_the_run_can_finish_and_the_driver_uses_it(self):
        fx = w9.load_fixtures_v9()
        world = {'name': 'w', 'fixtures': [f['fixture_id'] for f in fx], 'probe_fixture': FIXTURE, 'horizon_days': {f['fixture_id']: f['horizon_days'] for f in fx}}
        plan = hb.build_plan(world=world, delta_otif=0.2, ledger_total_at_plan_inr=321.0, rule_files_sha256={'x': 'b' * 64}, price_table_sha256='d' * 64,
                             bench_files_sha256={'y': 'a' * 64}, configs={p: 'c' * 64 for p in hb.PROFILE_ORDER})
        sarvam = {m['id'] for m in hb.MODELS if m['provider'] == 'sarvam'}
        worst = sum(hb.episode_request_cap(world, s['fixture_id'], s['arm']) if s['model'] in sarvam else (hb.ADVISOR_CALLS_PER_EPISODE if s['arm'] != hb.BASELINE else 0)
                    for s in plan['queue'] + plan['extension']['queue'])
        self.assertEqual(plan['stops']['provider_request_cap'], worst)
        self.assertGreater(worst, bc.PROVIDER_REQUEST_CAP)                      # the old 1500 would have halted the run partway
        self.assertGreater(plan['estimate']['extension_extra_inr']['central'], 0)
        self.assertGreater(plan['estimate']['extension_extra_inr']['central'], plan['estimate']['expected_sarvam_inr'] * 0.5)


@need_pi
class ThroughPi(unittest.TestCase):
    def episode(self, profile):
        support.fresh_ledger(160.43)
        seen = []
        inner = advancing_edge(w9.fixture_by_id(FIXTURE)['horizon_days'])

        def edge(req):
            seen.append(req)
            return inner(req)
        with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
            res = bee.run_profile_episode(profile, FIXTURE, MODEL, PROVIDER, world='v0.9', fixtures=[FIXTURE], workdir=root, ledger_dir=ledger,
                                          **route(profile, edge))
        return res, seen

    def test_both_profiles_finish_on_v09_feasible_replayable_and_leak_free(self):
        for profile in hb.PROFILE_ORDER:
            with self.subTest(profile=profile):
                res, seen = self.episode(profile)
                g = res['grade']
                self.assertIsNone(res['stop'], res['stop'])
                self.assertTrue(g['completed'])
                self.assertTrue(g['verifier_feasible'], g['hard_violation_codes'])
                self.assertTrue(g['replay_reproduced'], g['replay_differences'])
                self.assertEqual(g['observation_leaks'], [])
                self.assertEqual(res['arm'], profile)
                self.assertEqual(len(res['request_bytes']), res['requests'])
                self.assertIsNotNone(g['metrics'])
                if profile == hb.BASELINE:
                    self.assertIsNone(res['manager'])
                else:
                    self.assertEqual(res['manager']['stop'], 'complete')

    def test_the_full_profiles_first_message_is_plain_pis(self):
        firsts = {}
        for profile in hb.PROFILE_ORDER:
            res, seen = self.episode(profile)
            first = json.loads(seen[0]['body'])['messages'][1]['content']
            firsts[profile] = first if isinstance(first, str) else ''.join(c.get('text', '') for c in first)
        self.assertTrue(firsts[hb.BASELINE].startswith('The plant is open. First observation:'))
        self.assertEqual(firsts[hb.BASELINE], firsts[hb.CANDIDATE])


class ThroughTheHarborCall(unittest.TestCase):
    """The runner's side of the Harbor route, with a stand-in for the container (no Docker here): the model route stays on the host shim, the
    token reaches the caller only as an argument, and the world's record is what gets graded."""

    def test_harbor_call_carries_port_token_and_limit_and_the_result_is_graded(self):
        calls = []

        def fake_harbor(**kw):
            calls.append({k: v for k, v in kw.items() if k != 'token'})
            self.assertTrue(kw['token'] and kw['port'] > 0)
            # the stand-in 'container' is the same agent run on the host, through the shim the caller started
            fixture = w9.fixture_by_id(kw['fixture_id'])
            world_dir = Path(kw['out']) / 'w'
            summary, stop = hme.run_agent(kw['profile'], kw['fixture_id'], 'The plant is open. First observation:\n' + json.dumps(w9.WorldSessionV9(fixture).initial_observation()),
                                          w9.WorldSessionV9(fixture).initial_observation(), base_url='http://127.0.0.1:%d/v1' % kw['port'], token=kw['token'],
                                          model_id=kw['model_id'], workdir=Path(kw['out']) / 'wd', world_dir=world_dir, max_decisions=40, pi_timeout=60)
            return {'reward': 1, 'driver_stop': stop, 'episode_json': str(world_dir / w9.EPISODE)}
        support.fresh_ledger(160.43)
        for profile in hb.PROFILE_ORDER:
            inner = advancing_edge(w9.fixture_by_id(FIXTURE)['horizon_days'])      # a fresh scripted model for each episode
            with self.subTest(profile=profile), support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
                res = bee.run_profile_episode(profile, FIXTURE, MODEL, PROVIDER, world='v0.9', fixtures=[FIXTURE], workdir=root, ledger_dir=ledger,
                                              harbor_run=fake_harbor, **route(profile, inner))
                self.assertIsNone(res['stop'], res['stop'])
                self.assertTrue(res['grade']['completed'])
                self.assertTrue(res['grade']['verifier_feasible'])
                self.assertEqual(calls[-1]['world_version'], 'v09')
                self.assertEqual(calls[-1]['timeout_sec'], 1200)
                self.assertEqual(calls[-1]['profile'], bee.profile_name(profile, 'v0.9'))
                self.assertNotIn('mock-key-held-by-python', json.dumps(res, default=str))
                self.assertNotIn('token', json.dumps(res, default=str).lower().replace('tokens', ''))

    def test_a_harbor_trial_with_no_verdict_and_no_record_is_a_machine_cut_off_not_a_score(self):
        support.fresh_ledger(160.43)
        with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
            with self.assertRaises(hb.MachineCutOff):
                bee.run_profile_episode(hb.BASELINE, FIXTURE, MODEL, PROVIDER, world='v0.9', fixtures=[FIXTURE], transports={PROVIDER: advancing_edge(10)},
                                        keys={PROVIDER: 'k'}, workdir=root, ledger_dir=ledger, allowance_inr=1.0,
                                        harbor_run=lambda **kw: {'reward': None, 'driver_stop': None, 'episode_json': None})

    def test_a_trial_that_stopped_with_a_reason_is_the_models_result_and_scores(self):
        support.fresh_ledger(160.43)
        with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
            res = bee.run_profile_episode(hb.BASELINE, FIXTURE, MODEL, PROVIDER, world='v0.9', fixtures=[FIXTURE], transports={PROVIDER: advancing_edge(10)},
                                          keys={PROVIDER: 'k'}, workdir=root, ledger_dir=ledger, allowance_inr=1.0,
                                          harbor_run=lambda **kw: {'reward': None, 'driver_stop': 'pi_error: timed out', 'episode_json': None})
            self.assertTrue(res['stop'])



class TheAdvisor(unittest.TestCase):
    def test_the_full_profile_is_refused_without_a_sarvam_route_and_a_budget_and_plain_pi_never_touches_sarvam(self):
        support.fresh_ledger(160.43)
        with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
            sent = []
            kw = dict(world='v0.9', fixtures=[FIXTURE], workdir=root, ledger_dir=ledger)
            with self.assertRaises(bc.BareCheckError):          # no Sarvam route for the advisor: refused before any request
                bee.run_profile_episode(hb.CANDIDATE, FIXTURE, MODEL, PROVIDER, transports={PROVIDER: lambda r: sent.append(r)}, keys={PROVIDER: 'k'},
                                        allowance_inr=1.0, **kw)
            with self.assertRaises(bc.BareCheckError):          # a Sarvam route but no run budget
                bee.run_profile_episode(hb.CANDIDATE, FIXTURE, MODEL, PROVIDER, transports={PROVIDER: lambda r: sent.append(r), 'sarvam': lambda r: sent.append(r)},
                                        keys={PROVIDER: 'k', 'sarvam': 'k'}, allowance_inr=1.0, **kw)
            self.assertEqual(sent, [])

    def test_the_plan_binds_the_advisor_table_and_counts_its_requests(self):
        plan = bp.build()
        self.assertEqual(plan['advisor']['model'], 'glm5.3')
        from supplychainworld import sarvam_prices_advisor as sap
        self.assertEqual(plan['advisor']['price_table_sha256'], sap.price_table_hash())
        self.assertIn('src/supplychainworld/sarvam_prices_advisor.py', set(bp.bench_files()) | set(bp.gate.BOUND_FILES))      # bound by the gate or by the benchmark, either way hashed


class TheAssumedPrices(unittest.TestCase):
    """The owner's rule (2026-12-31 18:42 UTC): until Sarvam publishes 2027 prices, sarvam-105b and DeepSeek 1214 are counted at DOUBLE, in the estimate and in the ledger."""

    def test_the_shim_refuses_an_assumed_table_that_is_cheaper_than_pinned_unhashed_or_for_an_unknown_model(self):
        from supplychainworld import harness_model_shim as hm, sarvam_adapter_v2 as sa
        entry = [{'id': 'sarvam-105b', 'provider': 'sarvam'}]
        good = {'sarvam-105b': (20.0, 50.0)}
        self.assertEqual(hm.Plan(entry, assumed_prices=good, assumed_prices_sha256=hm.assumed_prices_hash(good)).extra_prices(), good)
        for bad in ({'sarvam-105b': (5.0, 25.0)}, {'sarvam-105b': (10.0, 24.0)}, {'sarvam-105b': (1000.0, 25.0)}, {'sarvam-105b': (float('nan'), 25.0)},
                    {'glm5.3': (200.0, 400.0)}, {}, {'sarvam-105b': (True, 25.0)}):
            with self.assertRaises(hm.PlanError):
                hm.Plan(entry, assumed_prices=bad, assumed_prices_sha256=hm.assumed_prices_hash(bad) if bad and all(k in sa.PRICES_INR_PER_M for k in bad) else 'x')
        with self.assertRaises(hm.PlanError):
            hm.Plan(entry, assumed_prices=good, assumed_prices_sha256='0' * 64)
        with self.assertRaises(hm.PlanError):
            hm.Plan(entry, assumed_prices=good)

    def test_the_ledger_counts_an_introductory_model_at_double_through_the_real_shim(self):
        spent = {}
        for label, assumed in (('pinned', None), ('assumed', bp.plan_assumed_for_tests())):
            support.fresh_ledger(160.43)
            budget = bc.RunBudget(100, 160.43)
            with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
                res = bee.run_profile_episode(hb.BASELINE, FIXTURE, 'sarvam-105b', 'sarvam', world='v0.9', fixtures=[FIXTURE], workdir=root, ledger_dir=ledger,
                                              transports={'sarvam': advancing_edge(w9.fixture_by_id(FIXTURE)['horizon_days'])}, keys={'sarvam': 'mock-key-held-by-python'},
                                              budget=budget, assumed_prices=assumed)
            spent[label] = res['inr_this_episode'] / res['requests']          # per request: one request may follow the last advance (Pi's race), so counts can differ by one
        self.assertGreater(spent['pinned'], 0)
        # the ledger rounds each amount to 6 decimals, and an episode that ends when the game ends costs only a few thousandths of a paisa
        self.assertAlmostEqual(spent['assumed'], hb.ASSUMED_PRICE_FACTOR * spent['pinned'], delta=2e-6 * 3)

    def test_the_estimate_counts_those_two_models_at_double_and_nothing_else_moves(self):
        plan = bp.build()
        self.assertEqual(plan['assumed_prices']['status'], 'ASSUMED, not a published price')
        self.assertEqual(set(plan['assumed_prices']['prices']), set(hb.INTRO_MODELS))
        per = plan['estimate']['per_model']
        self.assertAlmostEqual(per['sarvam-105b']['inr_episodes_est'], 2 * hb.BARE_INR_PER_EPISODE['sarvam-105b'] * 15 * (1 + hb.FULL_COST_FACTOR), places=1)
        self.assertAlmostEqual(per['glm5.3-flash']['inr_episodes_est'], hb.BARE_INR_PER_EPISODE['glm5.3-flash'] * 15 * (1 + hb.FULL_COST_FACTOR), places=1)

    def test_the_price_check_accepts_the_double_rule_only_with_the_doubled_table_in_the_plan(self):
        from datetime import datetime, timezone
        now = datetime(2027, 1, 2, tzinfo=timezone.utc)
        conf = {'introductory_prices_read_utc': '2027-01-01T09:00:00Z', 'introductory_prices_read_by': 'an agent',
                'introductory_prices_status': 'no_2027_price_published_double_assumed'}
        plan = bp.build()
        self.assertTrue(bp.intro_prices_check(now, conf, plan)[0])
        self.assertFalse(bp.intro_prices_check(now, conf, None)[0])
        self.assertFalse(bp.intro_prices_check(now, conf, dict(plan, assumed_prices=None))[0])
        cheaper = dict(plan['assumed_prices'], prices={k: [x / 2 for x in v] for k, v in plan['assumed_prices']['prices'].items()})
        self.assertFalse(bp.intro_prices_check(now, conf, dict(plan, assumed_prices=cheaper))[0])


class TheIntroPrices(unittest.TestCase):
    OK = {'introductory_prices_read_by': 'an agent', 'introductory_prices_status': 'same_prices_shown_after_the_end_date'}

    def test_nothing_is_needed_before_the_indian_midnight_and_a_read_of_the_public_page_is_needed_after_it(self):
        from datetime import datetime, timezone
        d = lambda *a: datetime(*a, tzinfo=timezone.utc)
        self.assertTrue(bp.intro_prices_check(d(2026, 12, 31, 18, 29), None)[0])
        self.assertFalse(bp.intro_prices_check(d(2026, 12, 31, 18, 31), None)[0])
        good = dict(self.OK, introductory_prices_read_utc='2026-12-31T19:00:00Z')
        self.assertTrue(bp.intro_prices_check(d(2026, 12, 31, 19, 5), good)[0])
        self.assertFalse(bp.intro_prices_check(d(2027, 1, 2), dict(good, introductory_prices_read_utc='2026-12-31T10:00:00Z'))[0])       # read before the cutoff: stale
        self.assertFalse(bp.intro_prices_check(d(2027, 1, 2), dict(good, introductory_prices_read_utc='2027-03-01T00:00:00Z'))[0])      # from the future

    def test_a_page_that_still_shows_the_old_end_date_is_never_recorded_as_unchanged_and_the_record_needs_a_reader(self):
        from datetime import datetime, timezone
        now = datetime(2027, 1, 3, tzinfo=timezone.utc)
        base = dict(self.OK, introductory_prices_read_utc='2027-01-02T09:00:00Z')
        self.assertTrue(bp.intro_prices_check(now, base)[0])
        self.assertTrue(bp.intro_prices_check(now, dict(base, introductory_prices_status='repinned_to_published_2027_prices'))[0])
        for bad in ({'introductory_prices_status': 'unknown'}, {'introductory_prices_status': 'unchanged'}, {'introductory_prices_status': None},
                    {'introductory_prices_read_by': ''}, {'introductory_prices_read_by': 5}, {'introductory_prices_read_utc': 'not a date'},
                    {'introductory_prices_read_utc': '2027-01-02T09:00:00'}, {'introductory_prices_read_utc': 7}):
            self.assertFalse(bp.intro_prices_check(now, dict(base, **bad))[0], bad)
        for junk in (None, 5, [], 'x'):
            self.assertFalse(bp.intro_prices_check(now, junk)[0])


class TheRoute(unittest.TestCase):
    def test_the_plan_names_harbor_and_the_launch_script_refuses_any_other_route(self):
        import harness_benchmark_run as run
        plan = bp.build()
        self.assertEqual(plan['route'], 'harbor')
        self.assertIn("plan.get('route') != 'harbor'", Path(run.__file__).read_text())



if __name__ == '__main__':
    unittest.main()
