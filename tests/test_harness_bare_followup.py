"""Issue #131: the follow-up plan for the two models the first run did not test, the launch check that refuses a model no longer listed
as free, and the choice of plan. No model call, no network call (the public model list is a stand-in), no key."""
import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from test_harness_bare_check import GOOD
from test_harness_bare_run import Base, Fake, OK_GATE, make_run, REF
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_gate as gate
from supplychainworld import harness_bare_run as run

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / 'evidence' / 'harness-bare-check'
FOLLOW = json.loads((CHECK / 'plan_followup_1.json').read_text())
FIRST = json.loads((CHECK / 'plan.json').read_text())
INTELLECT, FLINT = 'prime-intellect/intellect-4:free', 'recursive/flint-v1.1:free'


def listing(*free, paid=(), extra=()):
    rows = [{'id': m, 'pricing': {'prompt': '0', 'completion': '0', 'request': '0'}} for m in free]
    rows += [{'id': m, 'pricing': {'prompt': '0.0000003', 'completion': '0.0000012'}} for m in paid]
    return rows + list(extra)


class TheFreeListing(unittest.TestCase):
    def test_listed_and_free_has_no_problem(self):
        self.assertEqual(bc.free_listing_problems([INTELLECT, FLINT], listing(INTELLECT, FLINT)), [])

    def test_a_model_that_is_missing_priced_or_oddly_priced_is_a_problem_by_name(self):
        out = bc.free_listing_problems(['recursive/flint-v1.0:free'], listing(INTELLECT, FLINT))      # the first run's Flint: gone from the list
        self.assertEqual(len(out), 1)
        self.assertIn('flint-v1.0', out[0])
        self.assertIn('not on the public model list', out[0])
        self.assertIn('price', bc.free_listing_problems([INTELLECT], listing(paid=[INTELLECT]))[0])
        for bad in ({}, None, {'prompt': 'free', 'completion': '0'}, {'prompt': None}, {'prompt': '0', 'completion': '1e-9'}, {'prompt': float('nan')}):
            row = [{'id': INTELLECT, 'pricing': bad}]
            self.assertTrue(bc.free_listing_problems([INTELLECT], row), bad)

    def test_a_list_that_is_not_a_list_is_never_a_pass(self):
        for junk in (None, {}, 'x', 3, {'data': []}):
            self.assertTrue(bc.free_listing_problems([INTELLECT], junk))
        self.assertEqual(bc.free_listing_problems([], listing()), [])

    @settings(max_examples=150, derandomize=True, suppress_health_check=list(HealthCheck), deadline=None)
    @given(st.lists(st.sampled_from(['0', 0, 0.0, '0.0', '1e-7', 1e-7, 'x', '', None, False, True]), min_size=2, max_size=4))
    def test_a_model_is_free_only_if_every_price_is_the_string_zero(self, prices):
        keys = ['prompt', 'completion'] + ['k%d' % i for i in range(2, len(prices))]
        row = [{'id': INTELLECT, 'pricing': dict(zip(keys, prices))}]
        problems = bc.free_listing_problems([INTELLECT], row)

        def zero(p):
            try:
                return type(p) is str and bool(p.strip()) and float(p) == 0.0
            except (TypeError, ValueError):
                return False
        self.assertEqual(problems == [], all(zero(p) for p in prices))


class TheLaunchCheck(unittest.TestCase):
    def checks(self, env, fn):
        return {c['name']: c['ok'] for c in bc.launch_checks(gate.gather(env, listing_fn=fn))}

    def test_a_plan_with_a_model_gone_from_the_free_list_is_refused_before_anything_starts(self):
        fn = lambda: listing(*[m['id'] for m in FIRST['models'] if m['provider'] == 'openrouter' and 'flint-v1.0' not in m['id']])   # noqa: E731
        self.assertFalse(self.checks({}, fn)['free models still listed as free'])
        fn_all = lambda: listing(*[m['id'] for m in FIRST['models'] if m['provider'] == 'openrouter'])        # noqa: E731
        self.assertTrue(self.checks({}, fn_all)['free models still listed as free'])

    def test_a_list_that_cannot_be_read_refuses_the_launch(self):
        def boom():
            raise OSError('network down')
        state = gate.gather({}, listing_fn=boom)
        self.assertFalse(state['models_free']['checked'])
        self.assertIn('OSError', state['models_free']['problems'][0])
        self.assertFalse(next(c for c in bc.launch_checks(state) if c['name'].startswith('free models'))['ok'])

    def test_a_missing_or_malformed_state_refuses(self):
        for state in ({}, {'models_free': None}, {'models_free': {'checked': True}}, {'models_free': {'checked': True, 'problems': ['x']}},
                      {'models_free': {'checked': False, 'problems': []}}):
            s = dict(copy.deepcopy(GOOD), **state)
            if not state:
                s.pop('models_free')
            self.assertFalse(next(c for c in bc.launch_checks(s) if c['name'].startswith('free models'))['ok'], state)

    def test_the_follow_up_plan_passes_the_free_check_with_both_models_listed_and_fails_if_either_is_not(self):
        env = {gate.PLAN_ENV: 'plan_followup_1.json'}
        self.assertTrue(self.checks(env, lambda: listing(INTELLECT, FLINT))['free models still listed as free'])
        self.assertFalse(self.checks(env, lambda: listing(INTELLECT))['free models still listed as free'])
        self.assertFalse(self.checks(env, lambda: listing(INTELLECT, paid=[FLINT]))['free models still listed as free'])
        self.assertFalse(self.checks(env, lambda: listing(INTELLECT, extra=[{'id': '~recursive/flint-latest:free', 'pricing': {'prompt': '0'}}]))
                         ['free models still listed as free'])                       # the alias is not the model: only the exact id counts

    def test_the_public_list_fetch_sends_no_key_and_reads_only_the_data_list(self):
        from supplychainworld import harness_live_transport as lt
        seen = []

        class Resp:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1): return self.body

        def opener(req, timeout):
            seen.append((req.full_url, dict(req.header_items()), timeout))
            return Resp(json.dumps({'data': listing(INTELLECT)}).encode())
        self.assertEqual(lt.fetch_public_model_list(opener)[0]['id'], INTELLECT)
        url, headers, timeout = seen[0]
        self.assertEqual(url, 'https://openrouter.ai/api/v1/models')
        self.assertFalse([k for k in headers if k.lower() in ('authorization', 'x-api-key')])
        self.assertEqual(timeout, 30)
        for body in (b'{}', b'[]', b'{"data": 3}', b'not json'):
            with self.assertRaises(Exception):
                lt.fetch_public_model_list(lambda r, timeout, b=body: Resp(b))


class TheReviewFixes(unittest.TestCase):
    def test_a_go_for_the_first_plan_does_not_open_the_follow_up_when_the_env_is_passed_as_a_dict(self):
        with tempfile.TemporaryDirectory() as d:
            first = json.loads((ROOT / 'evidence/harness-bare-check/plan.json').read_text())
            go = Path(d) / 'go.json'
            go.write_text(json.dumps({'message_id': 'm', 'plan_sha256': first['plan_sha256']}))
            self.assertTrue(gate.go_valid(go, gate.plan_path({})))                       # sanity: the first plan accepts its own go
            self.assertFalse(gate.go_valid(go, gate.plan_path({gate.PLAN_ENV: 'plan_followup_1.json'})))
            self.assertFalse(gate.go_valid(go, env={gate.PLAN_ENV: 'plan_followup_1.json'}))
            from unittest import mock
            with mock.patch.object(gate, 'GO', go):
                self.assertFalse(gate.go_valid(env={gate.PLAN_ENV: 'plan_followup_1.json'}))
                self.assertTrue(gate.gather({gate.PLAN_ENV: 'plan.json'})['run']['owner_go_present'] in (True, False))
                self.assertFalse(gate.gather({gate.PLAN_ENV: 'plan_followup_1.json'})['run']['owner_go_present'])

    def test_the_free_check_is_strict(self):
        ok = {'id': 'a/b:free', 'pricing': {'prompt': '0', 'completion': '0'}}
        self.assertEqual(bc.free_listing_problems(['a/b:free'], [ok]), [])
        for bad in (
            [dict(ok, pricing={'prompt': False, 'completion': False})],                   # float(False) == 0
            [dict(ok, pricing={'prompt': '0'})],                                          # no completion price
            [dict(ok, pricing={'prompt': 0, 'completion': 0})],                           # numbers, not the strings the list carries
            [dict(ok, pricing={'prompt': '0', 'completion': ''})],
            [dict(ok, pricing={'prompt': '0', 'completion': 'nan'})],
            [dict(ok, pricing={'prompt': '0', 'completion': '0.0000001'})],
            [dict(ok, pricing={'prompt': '0', 'completion': '1'}), ok],                   # duplicate id, paid first
            [ok, dict(ok, pricing={'prompt': '0', 'completion': '1'})],                   # duplicate id, paid last
            [{'id': 'a/b', 'pricing': {'prompt': '0', 'completion': '0'}}],               # no ':free'
        ):
            self.assertTrue(bc.free_listing_problems(['a/b:free' if bad[0]['id'].endswith(':free') else 'a/b'], bad), bad)

    def test_a_step_for_a_model_outside_the_plan_is_refused_before_any_call(self):
        plan = json.loads((ROOT / 'evidence/harness-bare-check/plan_followup_1.json').read_text())
        step = dict(plan['queue'][0], model='sarvam-105b', provider='sarvam')
        class R(run.Run):
            def __init__(self):
                self.plan = plan
        with self.assertRaises(run.RunStopped) as cm:
            R()._step(step)
        self.assertEqual(cm.exception.reason, 'not_started')

    def test_the_list_fetch_refuses_a_huge_body(self):
        from supplychainworld import harness_live_transport as lt
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1): return b'x' * (n if n > 0 else 10)
        with self.assertRaises(ValueError):
            lt.fetch_public_model_list(lambda r, timeout: Resp())


class TheListIsReadLast(unittest.TestCase):
    def test_a_launch_refused_for_another_reason_opens_no_socket_and_one_that_holds_reads_the_list_once(self):
        from unittest import mock
        from supplychainworld import harness_live_transport as lt
        calls = []
        with mock.patch.object(lt, 'fetch_public_model_list', side_effect=lambda *a, **k: calls.append(1) or listing(INTELLECT, FLINT)):
            checks = gate.check({gate.PLAN_ENV: 'plan_followup_1.json'})          # no go file, a test ledger: refused for other reasons
            self.assertFalse(all(c['ok'] for c in checks))
            self.assertEqual(calls, [])
            self.assertFalse(next(c for c in checks if c['name'].startswith('free models'))['ok'])        # not read yet is never a pass
            with mock.patch.object(gate, 'gather', side_effect=lambda env=None, listing_fn=None: dict(GOOD, models_free=(
                    {'checked': True, 'problems': bc.free_listing_problems(['x'], listing_fn())} if listing_fn else {'checked': False, 'problems': ['not yet']}))):
                gate.check({})
            self.assertEqual(calls, [1])


class ThePlanChoice(unittest.TestCase):
    def test_only_the_listed_plans_can_be_named_and_an_unknown_name_is_an_error(self):
        self.assertEqual(gate.plan_path({}).name, 'plan.json')
        self.assertEqual(gate.plan_path({gate.PLAN_ENV: ''}).name, 'plan.json')
        self.assertEqual(gate.plan_path({gate.PLAN_ENV: 'plan_followup_1.json'}).name, 'plan_followup_1.json')
        for bad in ('plan2.json', '../plan.json', '/etc/passwd', 'plan.json ', 'PLAN.JSON', 'plan_followup_1.json/../plan.json'):
            with self.assertRaises(bc.BareCheckError, msg=bad):
                gate.plan_path({gate.PLAN_ENV: bad})
        self.assertEqual(gate.doc_path({gate.PLAN_ENV: 'plan_followup_1.json'}).name, 'harness-bare-followup-1-plan.md')

    def test_a_go_for_one_plan_does_not_start_the_other(self):
        with tempfile.TemporaryDirectory() as t:
            go = Path(t) / 'go.json'
            go.write_text(json.dumps({'plan_sha256': FIRST['plan_sha256'], 'message_id': 'cmsg_x'}))
            self.assertTrue(gate.go_valid(go, CHECK / 'plan.json'))
            self.assertFalse(gate.go_valid(go, CHECK / 'plan_followup_1.json'))

    def test_probe_first_means_each_models_steps_are_together_and_start_with_its_probe(self):
        self.assertTrue(gate._probe_first(FIRST['queue']))
        self.assertTrue(gate._probe_first(FOLLOW['queue']))
        q = copy.deepcopy(FOLLOW['queue'])
        self.assertFalse(gate._probe_first(q[1:]))                                  # an episode first
        self.assertFalse(gate._probe_first(q[:11] + q[12:]))                        # the second model's probe dropped: it starts with an episode
        self.assertFalse(gate._probe_first(q[:5] + q[11:12] + q[5:11] + q[12:]))    # steps of two models interleaved
        self.assertFalse(gate._probe_first([]))

    def test_the_keys_check_asks_only_for_the_providers_of_the_plan(self):
        s = copy.deepcopy(GOOD)
        s['keys']['SARVAM_API_KEY'] = False
        self.assertFalse(next(c for c in bc.launch_checks(s) if c['name'].startswith('keys'))['ok'])           # both providers in the plan
        s['plan']['providers'] = ['openrouter']
        self.assertTrue(next(c for c in bc.launch_checks(s) if c['name'].startswith('keys'))['ok'])
        s['keys']['OPENROUTER_API_KEY'] = False
        self.assertFalse(next(c for c in bc.launch_checks(s) if c['name'].startswith('keys'))['ok'])
        s['plan'].pop('providers')
        s['keys']['OPENROUTER_API_KEY'] = True
        self.assertFalse(next(c for c in bc.launch_checks(s) if c['name'].startswith('keys'))['ok'])           # unknown providers: both are needed


class TheRunnableModels(unittest.TestCase):
    """The episode runner and the live transport allow exactly the models of the committed plans: the first six and the two follow-up models.
    The rehearsal of the follow-up plan found that Flint v1.1 was refused by both, and nothing else caught it."""

    def test_the_follow_up_models_are_runnable_and_nothing_near_them_is(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts'))
        import harness_bare_episode as ep
        from supplychainworld import harness_live_transport as lt
        self.assertEqual({m['id'] for m in bc.RUNNABLE_MODELS}, {m['id'] for m in bc.MODELS} | {INTELLECT, FLINT} | {'gemma4', 'deepseekv4.1-flash-1214'} | {'nvidia/nemotron-3-ultra-550b-a55b', 'qwen/qwen4-35b-a3b'})
        t = lt.HttpTransport('openrouter', 'http://127.0.0.1:1/x', live=False, still_ok=None, timeout=1, token=lt._BUILD)
        self.assertIn(FLINT, t.models)
        self.assertIn(INTELLECT, t.models)
        for bad in ('recursive/flint-latest:free', '~recursive/flint-latest:free', 'nvidia/nemotron-3-ultra-550b-a55b', 'prime-intellect/intellect-4',
                    'recursive/flint-v1.1', 'recursive/flint-v1.1:free ', 'baidu/ernie-5.5-flash-preview'):
            self.assertNotIn(bad, t.models, bad)
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(bc.BareCheckError, msg=bad):
                    ep.run_episode('s07-sudden-5d', bad, 'openrouter', transports={'openrouter': lambda r: self.fail('sent')}, keys={'openrouter': 'k'},
                                   workdir=Path(d) / 'ep0001', ledger_dir=Path(d) / 'ledger', allowance_inr=1.0)

    def test_a_follow_up_provider_prefix_is_in_the_folder_word_check(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts'))
        import harness_bare_episode as ep
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'recursive-ep'
            bad.mkdir()
            with self.assertRaises(bc.BareCheckError):
                ep.run_episode('s07-sudden-5d', FLINT, 'openrouter', transports={'openrouter': lambda r: self.fail('sent')}, keys={'openrouter': 'k'},
                               workdir=bad, ledger_dir=bad / 'ledger', allowance_inr=1.0)


class TheFollowUpPlanFile(unittest.TestCase):
    def test_it_is_exactly_the_two_models_by_exact_id_and_no_sarvam(self):
        self.assertEqual([m['id'] for m in FOLLOW['models']], [INTELLECT, FLINT])
        self.assertEqual({m['provider'] for m in FOLLOW['models']}, {'openrouter'})
        self.assertNotIn('latest', json.dumps(FOLLOW['models']))
        self.assertEqual(FOLLOW['queue_length'], 22)
        self.assertEqual([s['kind'] for s in FOLLOW['queue']].count('probe'), 2)
        self.assertEqual(FOLLOW['queue'], bc.build_queue(bc.FOLLOW_UP_MODELS))
        self.assertEqual(FOLLOW['spend']['expected_sarvam_inr'], 0)
        self.assertEqual(FOLLOW['estimate']['per_model'][INTELLECT]['inr_full_set_est'], 0.0)

    def test_it_says_what_it_follows_and_that_nothing_is_compared(self):
        self.assertEqual(FOLLOW['follow_up']['of_run'], '3ed5391d2b8b')
        self.assertEqual(FOLLOW['follow_up']['of_plan_sha256'], '1f797458e1dab035c6828c141a083d1cc516b28817a7e655ff86d047a02ddd08')
        self.assertEqual(FOLLOW['limits_of_two_repeats']['compared_models'], [])
        self.assertIn('stays `incomplete`', FOLLOW['follow_up']['why'])
        self.assertNotIn('follow_up', FIRST)

    def test_hash_doc_and_rebuild_agree_and_the_first_plan_is_untouched_by_the_follow_up(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts'))
        import harness_bare_plan as plan_script
        for plan, name, kw in ((FOLLOW, 'harness-bare-followup-1-plan.md', {'follow_up': True}), (FIRST, 'harness-bare-check-plan.md', {})):
            self.assertEqual(bc.plan_hash(plan), plan['plan_sha256'])
            doc = (ROOT / 'docs' / name).read_text()
            self.assertEqual(re.search(r'plan_sha256: `([0-9a-f]{64})`', doc).group(1), plan['plan_sha256'])
            self.assertEqual(plan, plan_script.build(ledger_total=plan['spend']['ledger_total_at_plan_inr'], **kw))
            self.assertTrue(gate.bound_ok(plan))
        self.assertNotEqual(FOLLOW['plan_sha256'], FIRST['plan_sha256'])

    def test_the_first_plan_of_run_3ed5391d2b8b_is_kept_unedited(self):
        old = json.loads((CHECK / 'plan_of_run_3ed5391d2b8b.json').read_text())
        self.assertEqual(old['plan_sha256'], '1f797458e1dab035c6828c141a083d1cc516b28817a7e655ff86d047a02ddd08')
        self.assertEqual(bc.plan_hash(old), old['plan_sha256'])


class TheFollowUpThroughTheDriver(Base):
    def test_all_22_steps_run_nothing_is_compared_and_the_verdict_stays_incomplete(self):
        fake = Fake(self.repo)
        make_run(self.env, self.repo, fake, plan=FOLLOW).run()
        self.assertEqual(len(fake.calls), 22)
        self.assertEqual({c[0] for c in fake.calls}, {INTELLECT, FLINT})
        state = json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, self.claim()['run_id'])))
        self.assertEqual(state['status'], 'finished')
        result = state['result']
        self.assertEqual(result['verdict'], 'incomplete')
        self.assertEqual(result['models'], [INTELLECT, FLINT])
        self.assertEqual(result['not_tested'], [])

    def test_a_rate_limited_follow_up_model_is_not_tested_and_the_other_still_runs(self):
        def patch(step, translation, result):
            if step['kind'] == 'probe' and step['model'] == INTELLECT:
                result['probe'] = dict(result['probe'], accepted_actions=0, completed=False, feasible=False, replay=False, provider_limited=True)
        fake = Fake(self.repo, patch=patch)
        make_run(self.env, self.repo, fake, plan=FOLLOW, sleep=lambda s: None).run()
        state = json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, self.claim()['run_id'])))
        self.assertEqual(state['result']['not_tested'], [INTELLECT])
        self.assertEqual(len([c for c in fake.calls if c[0] == FLINT]), 11)


if __name__ == '__main__':
    unittest.main()
