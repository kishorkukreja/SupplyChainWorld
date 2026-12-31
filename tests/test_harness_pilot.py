"""Issue #60 pilot: arms, queue, plan, the driver (claim, push after every episode, resume, caps) and whole episodes through stock Pi for every arm.
No model call, no key, no network. The model is a scripted mock at the network edge; these tests say nothing about model ability.

Property: the queue always holds every arm for every cell, the probe comes first, the summary never crashes on any rows and counts what it is given,
the run stops at its cap whatever the spend per episode. End to end: a pilot run through the committed driver on real git remotes (fake episodes),
and one episode per arm through real Pi with a mock edge, checked and replayed by the independent checker.
"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import harness_pilot_episode as pe  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_run as run  # noqa: E402
from supplychainworld import harness_config as hc  # noqa: E402
from supplychainworld import harness_manager as hmg  # noqa: E402
from supplychainworld import harness_pilot as hp  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import world_mcp_v7 as w  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
import bare_dry_run as dry  # noqa: E402
from test_harness_bare_run import BASE, Env, GOOD_PROBE, LEDGER_REL, OK_GATE, git  # noqa: E402
from test_harness_model_shim import reply  # noqa: E402
from test_harness_pi_runtime import need_pi  # noqa: E402

SLOW = settings(max_examples=25, deadline=None, suppress_health_check=list(HealthCheck), derandomize=True)
ROOT = Path(__file__).resolve().parents[1]


def make_plan(models=hp.PILOT_MODELS, **over):
    pilot_bound = {'harness/pi/manager/decisions_s01.json': 'a' * 64}
    configs = {a: 'c' * 64 for a in hp.ARMS}
    plan = hp.build_plan(pilot_bound=pilot_bound, ledger_total_at_plan_inr=BASE, rule_files_sha256={'x': 'b' * 64}, price_table_sha256='d' * 64,
                         reference_sha256='e' * 64, dry_run_sha256='f' * 64, configs=configs, models=models)
    plan.update(over)
    plan['plan_sha256'] = bc.plan_hash(plan)
    return plan


class Rules(unittest.TestCase):
    def test_queue_has_the_probe_first_and_every_arm_in_every_cell(self):
        q = hp.build_queue()
        for m in hp.PILOT_MODELS:
            mine = [s for s in q if s['model'] == m['id']]
            self.assertEqual((mine[0]['kind'], mine[0]['arm'], mine[0]['fixture_id'], mine[0]['repeat']), ('probe', 'bare', hp.PROBE_FIXTURE, 0))
            eps = mine[1:]
            self.assertEqual(len(eps), m['repeats'] * len(m['fixtures']) * len(hp.ARMS))
            for r in range(1, m['repeats'] + 1):
                for f in m['fixtures']:
                    self.assertEqual([s['arm'] for s in eps if s['repeat'] == r and s['fixture_id'] == f], list(hp.ARM_ORDER))
            self.assertEqual(len({(s['fixture_id'], s['repeat'], s['arm']) for s in eps}), len(eps))     # no cell twice

    def test_the_committed_comparisons_use_known_arms(self):
        for arm, against, what in hp.COMPARISONS:
            self.assertIn(arm, hp.ARMS)
            self.assertIn(against, hp.ARMS)
            self.assertTrue(what)

    def test_every_arm_names_files_that_exist_and_has_a_distinct_config_hash(self):
        hashes = {}
        for a in hp.ARMS:
            hashes[a] = pe.arm_config_hash(a)
            _, _, path = pe.arm_switches(a)
            if path is not None:
                self.assertTrue(Path(path).exists(), a)
        self.assertEqual(len(set(hashes.values())), len(hashes))
        self.assertEqual(hashes['bare'], hc.config_hash(hc.build_config({})))          # the bare arm is Pi bare, the same hash as every earlier run

    def test_the_plan_carries_what_the_driver_and_checkpoint_read(self):
        p = make_plan()
        self.assertEqual(p['plan_sha256'], bc.plan_hash(p))
        self.assertGreater(p['estimate']['expected_sarvam_inr'], 0)
        self.assertEqual(p['spend']['allowance_inr'], bc.allowance_for(BASE))
        self.assertEqual(p['schema'], hp.SCHEMA)
        self.assertIsNone(p['reporting']['verdict'])
        run.bc.RunBudget.from_plan(p)
        for m in p['models']:
            e = p['estimate']['per_model'][m['id']]
            self.assertIn('inr_probe_est', e)
            self.assertIn('inr_full_set_est', e)

    def test_unknown_arm_is_refused(self):
        with self.assertRaises(bc.BareCheckError):
            pe.arm_switches('mgr_magic')

    def test_the_pilot_plan_is_not_a_bare_plan_and_a_bare_plan_is_not_a_pilot_plan(self):
        bare = json.loads((ROOT / 'evidence' / 'harness-bare-check' / 'plan.json').read_text())
        with self.assertRaises(run.RunStopped):
            hp.PilotRun(bare, repo='.', remote=None, episode_fn=None, reference_rows=[], ledger_path='.', row_fn=None, probe_facts_fn=None)


class PlanScript(unittest.TestCase):
    def test_the_real_plan_builds_has_no_run_limit_and_names_every_pilot_file(self):
        import harness_pilot_plan as pp
        plan = pp.build(ledger_total=BASE)
        self.assertEqual(plan['plan_sha256'], bc.plan_hash(plan))
        self.assertGreater(plan['estimate']['expected_sarvam_inr'], 0)
        self.assertNotIn('pilot_cap_inr', json.dumps(plan))
        self.assertTrue(pp.pilot_bound_ok(plan))
        self.assertEqual(len({a['config_sha256'] for a in plan['arms'].values()}), len(hp.ARMS))
        self.assertEqual(set(plan['bound']['pilot_files_sha256']), set(pp.PILOT_FILES))
        self.assertTrue(all((ROOT / f).exists() for f in pp.PILOT_FILES))

    def test_a_changed_pilot_file_or_a_missing_one_fails_the_pilot_check(self):
        import harness_pilot_plan as pp
        plan = pp.build(ledger_total=BASE)
        bad = copy.deepcopy(plan)
        first = sorted(bad['bound']['pilot_files_sha256'])[0]
        bad['bound']['pilot_files_sha256'][first] = '0' * 64
        self.assertFalse(pp.pilot_bound_ok(bad))
        bad = copy.deepcopy(plan)
        bad['bound']['pilot_files_sha256'].pop(first)
        self.assertFalse(pp.pilot_bound_ok(bad))
        self.assertFalse(pp.pilot_bound_ok({}))


class CommittedPlan(unittest.TestCase):
    """The committed pilot plan must be the one the launch gate and the pilot check accept. A change to any bound file makes this fail until the plan is rebuilt."""
    ENV = {'SCW_BARE_PLAN': 'plan_pilot_1.json'}

    def test_the_committed_plan_is_registered_hashed_quoted_and_bound(self):
        import re
        import harness_pilot_plan as pp
        import harness_pilot_run as launch
        from supplychainworld import harness_bare_gate as gate
        launch.register_plan()
        path = gate.plan_path(self.ENV)
        plan = json.loads(path.read_text())
        self.assertEqual(plan['plan_sha256'], bc.plan_hash(plan))
        self.assertEqual(plan['schema'], hp.SCHEMA)
        doc = gate.doc_path(self.ENV).read_text()
        self.assertEqual(re.search(r'plan_sha256:\s*`?([0-9a-f]{64})', doc).group(1), plan['plan_sha256'])
        self.assertTrue(gate.bound_ok(plan), 'a bound file changed: rebuild the plan with scripts/harness_pilot_plan.py and scripts/harness_pilot_doc.py')
        self.assertTrue(pp.pilot_bound_ok(plan), 'a pilot file changed: rebuild the plan')
        self.assertEqual(plan['queue'], hp.build_queue())
        self.assertEqual({a: v['config_sha256'] for a, v in plan['arms'].items()}, {a: pe.arm_config_hash(a) for a in hp.ARMS})
        self.assertEqual(plan['spend']['allowance_inr'], bc.allowance_for(plan['spend']['ledger_total_at_plan_inr']))

    def test_only_the_pilot_plan_is_added_and_any_other_name_is_still_refused(self):
        import harness_pilot_run as launch
        from supplychainworld import harness_bare_gate as gate
        saved = dict(gate.PLAN_FILES)
        try:
            before = set(gate.PLAN_FILES)
            launch.register_plan()
            self.assertEqual(set(gate.PLAN_FILES) - before - {'plan_pilot_1.json'}, set())
            for name in ('plan.json', 'plan_followup_1.json', 'plan_gemma_deepseek_1.json'):
                self.assertIn(name, gate.PLAN_FILES)
            with self.assertRaises(bc.BareCheckError):
                gate.plan_path({'SCW_BARE_PLAN': 'plan_pilot_2.json'})
        finally:
            gate.PLAN_FILES.clear()
            gate.PLAN_FILES.update(saved)


def fake_row(step, completed=True, scored=True, metrics=None, invalid=0):
    return {'model': step['model'], 'fixture_id': step['fixture_id'], 'repeat': step['repeat'], 'completed': completed, 'scored': scored,
            'feasible': True if scored else None, 'replay': True if scored else None, 'leaks': 0, 'invalid_actions': invalid,
            'metrics': metrics if scored else None, 'zero_quantity_accepted': 0, 'harness_loss': False, 'provider_loss': False}


class FakeEpisodes:
    """Follows the episode contract and appends Sarvam spend to the ledger file (durable only where the driver pushed it)."""

    def __init__(self, repo, inr=1.0, metrics=None, manager=None):
        self.ledger = Path(repo) / LEDGER_REL
        self.inr, self.metrics, self.manager = inr, metrics, manager
        self.calls = []

    def spent(self):
        return BASE + sum(json.loads(x)['inr'] for x in self.ledger.read_text().splitlines() if x.strip())

    def __call__(self, step, budget, translation):
        self.calls.append(dict(step))
        inr = 0.0
        if step['provider'] == 'sarvam':
            inr = self.inr
            with open(self.ledger, 'a') as f:
                f.write(json.dumps({'inr': inr}) + '\n')
        metrics = self.metrics(step) if callable(self.metrics) else (self.metrics or {'net_cost': 100.0, 'unit_days_late': 2, 'otif_orders_met': 1})
        return {'model': step['model'], 'provider': step['provider'], 'fixture_id': step['fixture_id'], 'stop': None, 'requests': 20,
                'inr_this_episode': inr, 'probe': dict(GOOD_PROBE, spent_inr=inr), 'arm': step.get('arm'),
                'row': fake_row(step, metrics=metrics), 'manager': self.manager if step.get('arm') != 'bare' else None}


def make_run(env, repo, fake, plan, queue=None, **kw):
    return hp.PilotRun(plan, repo=repo, remote=run.Remote(repo), episode_fn=fake, reference_rows=[], ledger_path=Path(repo) / LEDGER_REL,
                       row_fn=lambda r, rep: dict(r['row'], repeat=rep), probe_facts_fn=lambda r: r['probe'], queue=queue, spent_fn=fake.spent,
                       gate_fn=kw.pop('gate_fn', OK_GATE), **kw)


class Driver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = Env(self.tmp.name)
        self.repo = self.env.clone()
        self.plan = make_plan()

    def tearDown(self):
        self.tmp.cleanup()

    def state_on_origin(self):
        claim = json.loads(self.env.origin_file(run.CLAIM_REL))
        return claim, json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, claim['run_id'])))

    def rows_on_origin(self, run_id):
        return [json.loads(x) for x in self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, run_id)).splitlines()]

    def test_the_whole_pilot_runs_every_step_once_with_its_arm_and_ends_descriptive(self):
        fake = FakeEpisodes(self.repo, inr=0.5)
        result = make_run(self.env, self.repo, fake, self.plan).run()
        self.assertEqual(len(fake.calls), len(self.plan['queue']))
        self.assertEqual([c['arm'] for c in fake.calls], [s['arm'] for s in self.plan['queue']])
        self.assertEqual(result['verdict'], 'descriptive')
        claim, state = self.state_on_origin()
        self.assertEqual(claim['status'], 'finished')
        self.assertIsNone(state['result']['verdict'])
        rows = self.rows_on_origin(claim['run_id'])
        self.assertTrue(all('arm' in r for r in rows))
        res = json.loads(self.env.origin_file('%s/%s/result.json' % (run.RUNS_REL, claim['run_id'])))
        self.assertEqual(res['kind'], 'descriptive')
        self.assertIsNone(res['verdict'])

    def test_a_pilot_file_changing_mid_run_stops_before_the_next_episode(self):
        fake = FakeEpisodes(self.repo, inr=0.5)
        ok = iter([True, True, False])
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, self.plan, step_check=lambda: next(ok, False)).run()
        self.assertEqual(cm.exception.reason, 'pilot_files_changed')
        self.assertEqual(len(fake.calls), 2)

    def test_the_checkpoint_pauses_when_the_first_sarvam_model_costs_over_one_and_a_half_times_its_estimate(self):
        est = self.plan['estimate']['per_model']['glm5.3-flash']
        per = (est['inr_probe_est'] + est['inr_full_set_est']) * 2.0 / (est['episodes'] + 1)
        fake = FakeEpisodes(self.repo, inr=per)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, self.plan).run()
        self.assertEqual(cm.exception.reason, 'checkpoint')
        self.assertEqual(self.state_on_origin()[0]['status'], 'paused_checkpoint')

    def test_a_crash_resumes_without_repeating_a_finished_step(self):
        fake = FakeEpisodes(self.repo, inr=0.2)
        n = {'k': 0}
        orig = fake.__call__

        def crashy(step, budget, translation):
            n['k'] += 1
            if n['k'] == 9:
                raise RuntimeError('the container died')
            return orig(step, budget, translation)
        r1 = make_run(self.env, self.repo, fake, self.plan)
        r1.episode_fn = crashy
        with self.assertRaises(RuntimeError):
            r1.run()
        claim, state = self.state_on_origin()
        before = self.rows_on_origin(claim['run_id'])
        self.assertEqual(len(before), 8)
        fake2 = FakeEpisodes(self.env.clone(), inr=0.2)
        fake2.ledger.write_text(fake.ledger.read_text())
        repo2 = fake2.ledger.parents[1]
        result = make_run(self.env, repo2, fake2, self.plan, resume_run_id=claim['run_id'], ack_takeover=True).run()
        self.assertEqual(result['verdict'], 'descriptive')
        done_first = {(r['model'], r['fixture_id'], r['repeat'], r['kind'], r['arm']) for r in before}
        again = {(c['model'], c['fixture_id'], c['repeat'], c['kind'], c['arm']) for c in fake2.calls}
        self.assertFalse(done_first & again)
        self.assertEqual(len(done_first) + len(fake2.calls), len(self.plan['queue']))

    def test_an_integrity_failure_in_any_arm_stops_the_whole_run(self):
        fake = FakeEpisodes(self.repo)
        orig = fake.__call__

        def bad(step, budget, translation):
            r = orig(step, budget, translation)
            if step.get('arm') == 'mgr_s01':
                r['row'] = dict(r['row'], feasible=False)
            return r
        r = make_run(self.env, self.repo, fake, self.plan)
        r.episode_fn = bad
        with self.assertRaises(run.RunStopped) as cm:
            r.run()
        self.assertEqual(cm.exception.reason, 'integrity')

    def test_a_probe_that_fails_sets_the_model_aside_and_runs_nothing_for_it(self):
        fake = FakeEpisodes(self.repo)
        orig = fake.__call__

        def bad(step, budget, translation):
            r = orig(step, budget, translation)
            if step['kind'] == 'probe' and step['provider'] == 'openrouter':
                r['probe'] = dict(GOOD_PROBE, accepted_actions=0)
            return r
        r = make_run(self.env, self.repo, fake, self.plan)
        r.episode_fn = bad
        r.run()
        self.assertFalse([c for c in fake.calls if c['provider'] == 'openrouter' and c['kind'] == 'episode'])

    def test_a_second_pilot_cannot_start_while_one_holds_the_claim(self):
        fake = FakeEpisodes(self.repo)
        make_run(self.env, self.repo, fake, self.plan).start()
        other = self.env.clone()
        f2 = FakeEpisodes(other)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, other, f2, self.plan).run()
        self.assertEqual(cm.exception.reason, 'claimed')
        self.assertEqual(f2.calls, [])

    def test_a_plan_whose_hash_is_wrong_is_refused(self):
        p = copy.deepcopy(self.plan)
        p['purpose'] += ' changed'
        with self.assertRaises(run.RunStopped):
            make_run(self.env, self.repo, FakeEpisodes(self.repo), p)


def result_row(model, arm, fixture, repeat, **kw):
    metrics = kw.pop('metrics', {'net_cost': 100.0, 'unit_days_late': 1.0, 'otif_orders_met': 1})
    row = {'completed': kw.pop('completed', True), 'scored': kw.pop('scored', True), 'invalid_actions': kw.pop('invalid', 0), 'metrics': metrics}
    return {'kind': 'episode', 'model': model, 'fixture_id': fixture, 'repeat': repeat, 'arm': arm, 'row': row, 'requests': 10, 'inr': kw.pop('inr', 0.0),
            'manager': kw.pop('manager', None)}


class Summary(unittest.TestCase):
    def test_paired_differences_use_only_cells_where_both_arms_were_scored(self):
        rows = []
        for f, base, mgr in (('f1', 100.0, 80.0), ('f2', 100.0, 90.0), ('f3', 100.0, 70.0)):
            rows.append(result_row('m', 'bare', f, 1, metrics={'net_cost': base, 'unit_days_late': 2, 'otif_orders_met': 1}))
            rows.append(result_row('m', 'mgr_neutral', f, 1, metrics={'net_cost': mgr, 'unit_days_late': 1, 'otif_orders_met': 1}, scored=(f != 'f3')))
        s = hp.summarize(rows)
        e = [p for p in s['paired'] if p['arm'] == 'mgr_neutral' and p['model'] == 'm'][0]
        self.assertEqual(e['cells'], 2)
        self.assertEqual(e['mean_diff_net_cost'], -15.0)
        self.assertIsNone(s['verdict'])

    @given(st.lists(st.fixed_dictionaries({
        'model': st.sampled_from(['a', 'b']), 'arm': st.sampled_from(list(hp.ARMS) + ['junk']), 'fixture_id': st.sampled_from(['f1', 'f2']),
        'repeat': st.integers(0, 2), 'kind': st.sampled_from(['episode', 'probe']), 'requests': st.integers(0, 50),
        'inr': st.floats(0, 5, allow_nan=False),
        'row': st.fixed_dictionaries({'completed': st.booleans(), 'scored': st.booleans(), 'invalid_actions': st.integers(0, 5),
                                      'metrics': st.one_of(st.none(), st.fixed_dictionaries({'net_cost': st.floats(-1e6, 1e6, allow_nan=False),
                                                                                              'unit_days_late': st.integers(0, 50),
                                                                                              'otif_orders_met': st.integers(0, 5)}))})}),
        max_size=40))
    @SLOW
    def test_property_the_summary_counts_what_it_is_given_and_never_crashes(self, rows):
        s = hp.summarize(rows)
        eps = [r for r in rows if r['kind'] == 'episode' and r['arm'] in hp.ARMS]
        self.assertEqual(sum(a['episodes'] for m in s['per_model_arm'].values() for a in m.values()), len(eps))
        self.assertEqual(sum(a['invalid_actions'] for m in s['per_model_arm'].values() for a in m.values()), sum(r['row']['invalid_actions'] for r in eps))
        self.assertIsNone(s['verdict'])
        json.dumps(s)

    def test_manager_counts_are_summed_per_arm(self):
        rows = [result_row('m', 'mgr_s01', 'f1', r, manager={'off_decision_calls': 2, 'no_call_decisions': 1, 'stop': 'complete'}) for r in (1, 2)]
        s = hp.summarize(rows)['per_model_arm']['m']['mgr_s01']
        self.assertEqual((s['off_decision_calls'], s['no_call_decisions'], s['manager_stops']), (4, 2, {'complete': 2}))


def scripted_edge():
    """A mock model: advances the day when asked to, writes a short plan, otherwise says done. It does not produce or buy anything."""
    def answer(req, n):
        usage = {'prompt_tokens': 5, 'completion_tokens': 1}
        body = json.loads(req['body'])
        last = body['messages'][-1]
        text = last['content'] if isinstance(last['content'], str) else ''.join(c.get('text', '') for c in last['content'])
        if last['role'] == 'user' and (text.startswith('Decision "advance"') or text.startswith('Decision "step 4"')):
            return reply(calls=[{'id': 'a%d' % n, 'type': 'function', 'function': {'name': 'mcp__world__advance_day', 'arguments': '{}'}}], usage=usage)
        if last['role'] == 'user' and text.startswith('Before the first action'):
            return reply(content='Watch the supplier and protect the key order.', usage=usage)
        if last['role'] == 'user' and text.startswith('The plant is open'):
            return reply(content='ok', usage=usage)
        return reply(content='done', usage=usage)
    return answer


@need_pi
class ThroughPi(unittest.TestCase):
    def episode(self, arm, fixture='s07-sudden-5d'):
        support.fresh_ledger(160.43)
        edge_calls = []
        inner = scripted_edge()
        bare = dry.scripted_edge(dry.scripted_calls(w.fixture_by_id(fixture)))

        def edge(request):
            edge_calls.append(request)
            return bare(request) if arm == 'bare' else inner(request, len(edge_calls))
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
            res = pe.run_arm_episode(arm, fixture, 'nvidia/nemotron-3-ultra-550b-a55b:free', 'openrouter', transports={'openrouter': edge},
                                     keys={'openrouter': 'mock-key-held-by-python'}, workdir=root, ledger_dir=ledger, allowance_inr=1.0)
        return res, edge_calls

    def test_every_arm_completes_through_pi_is_feasible_replayable_and_leak_free(self):
        for arm in hp.ARM_ORDER:
            with self.subTest(arm=arm):
                res, calls = self.episode(arm)
                g = res['grade']
                self.assertIsNone(res['stop'], res['stop'])
                self.assertTrue(g['completed'])
                self.assertTrue(g['verifier_feasible'])
                self.assertTrue(g['replay_reproduced'])
                self.assertEqual(g['observation_leaks'], [])
                self.assertEqual(res['arm'], arm)
                if arm == 'bare':
                    self.assertIsNone(res['manager'])
                else:
                    self.assertEqual(res['manager']['stop'], 'complete')
                    self.assertEqual(res['manager']['asked_by_decision']['advance'], 5)
                    self.assertNotIn('text', json.dumps(res['manager']))                  # counts and hashes only
                self.assertEqual(res['request_bytes'] and len(res['request_bytes']), res['requests'])

    def test_the_first_message_of_a_managed_arm_is_the_bare_arms_first_message(self):
        res, calls = self.episode('mgr_neutral')
        first = json.loads(calls[0]['body'])['messages'][1]['content']
        first = first if isinstance(first, str) else ''.join(c.get('text', '') for c in first)
        self.assertTrue(first.startswith('The plant is open. First observation:'))

    def test_a_managed_arm_with_the_plan_sends_the_plan_back_and_the_skills_arm_sends_the_notes(self):
        res, calls = self.episode('mgr_s01_plan')
        text = ' '.join(c['body'].decode() if isinstance(c['body'], bytes) else c['body'] for c in calls)
        self.assertIn('Your plan (written on day 1)', text)
        self.assertNotIn('Notes on method', text)
        res, calls = self.episode('mgr_s01_skills')
        text = ' '.join(c['body'].decode() if isinstance(c['body'], bytes) else c['body'] for c in calls)
        self.assertIn('Notes on method', text)
        self.assertNotIn('Your plan', text)

    def test_the_neutral_arm_never_sends_a_domain_word_in_a_decision_prompt(self):
        res, calls = self.episode('mgr_neutral')
        decisions = []
        for c in calls:
            for m in json.loads(c['body'])['messages']:
                c0 = m.get('content') or ''
                t = c0 if isinstance(c0, str) else ''.join(x.get('text', '') for x in c0)
                if m['role'] == 'user' and t.startswith('Decision "'):
                    decisions.append(t)
        self.assertTrue(decisions)
        for t in set(decisions):
            self.assertNotIn('Notes on method', t)
            for word in ('rate_card', 'penalty', 'order_id', 'recovery_offers', 'lots'):
                self.assertNotIn(word, t)


if __name__ == '__main__':
    unittest.main()
