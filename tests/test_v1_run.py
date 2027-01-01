"""The v1 plan, the three-arm analysis and the run driver (`V1Run`). No model call, no key, no network; episodes are fakes that follow the episode contract.

Property: the analysis never raises on any rows, an arm compared with a copy of itself never passes the delivery gate, swapping the arms flips the sign, the
queue always holds the probe first. End to end: a trial run through the committed driver on real git remotes, its stop at the plan's own INR limit, a crash and
resume without repeating a finished step, and the committed-plan shape the launch gate reads. These say nothing about model ability."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_bare_run as run  # noqa: E402
from supplychainworld import v1_analysis as va  # noqa: E402
from supplychainworld import v1_plan as vp  # noqa: E402
from supplychainworld import v1_run as vr  # noqa: E402
from test_harness_bare_run import BASE, Env, GOOD_PROBE, LEDGER_REL, OK_GATE  # noqa: E402

SLOW = settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck), derandomize=True)
PLAN = vp.build_plan('trial', ledger_total_at_plan_inr=BASE)
FULL = vp.build_plan('full', ledger_total_at_plan_inr=BASE)


class ThePlan(unittest.TestCase):
    def test_the_trial_is_four_games_probe_first_stopping_at_inr_40_and_spends_within_the_project_allowance(self):
        self.assertEqual(PLAN['schema'], vp.SCHEMA)
        self.assertEqual(PLAN['queue_length'], 4)
        self.assertEqual(PLAN['queue'][0]['kind'], 'probe')
        self.assertEqual({s['model'] for s in PLAN['queue']}, {'glm5.3-flash'})
        self.assertEqual({s['arm'] for s in PLAN['queue']}, {'basic', 'onestep', 'full'})
        self.assertEqual(PLAN['stops']['run_stop_inr'], 40.0)
        self.assertEqual(PLAN['spend']['allowance_inr'], bc.allowance_for(BASE))
        self.assertEqual(PLAN['spend']['ledger_total_at_plan_inr'], BASE)
        self.assertIsNone(PLAN['analysis'].get('verdict'))

    def test_the_second_trial_is_ten_day_games_of_every_arm_and_the_winnable_case_with_its_own_stop(self):
        p = vp.build_plan('trial2', ledger_total_at_plan_inr=BASE)
        self.assertEqual(p['queue'][0]['kind'], 'probe')
        self.assertEqual([(s['arm'], s['fixture_id']) for s in p['queue']], [('basic', 's09-warned-delayed-10d'), ('onestep', 's09-warned-delayed-10d'),
                                                                               ('full', 's09-warned-delayed-10d'), ('full', 's09-alt-cheaper-winnable-10d')])
        self.assertEqual(p['stops']['run_stop_inr'], vp.TRIAL2_STOP_INR)
        self.assertEqual(p['plan_sha256'], bc.plan_hash(p))

    def test_the_hash_is_the_plans_own_and_changes_with_any_field(self):
        self.assertEqual(PLAN['plan_sha256'], bc.plan_hash(PLAN))
        other = copy.deepcopy(PLAN)
        other['queue'][1]['fixture_id'] = 's09-warned-delayed-10d'
        self.assertNotEqual(bc.plan_hash(other), PLAN['plan_sha256'])

    def test_it_has_what_the_launch_gate_reads(self):
        self.assertEqual(set(PLAN['bound']['rule_files_sha256']) & set(gate.BOUND_FILES), set(gate.BOUND_FILES))
        for k in ('price_table_sha256',):
            self.assertIn(k, PLAN['bound'])
        self.assertIn('eval19_5_reference_sha256', PLAN['inputs'])
        self.assertIn('dry_run_sha256', PLAN['inputs'])
        self.assertTrue(vp.bound_ok(PLAN))

    def test_a_changed_v1_file_is_caught_by_the_bound_check(self):
        broken = copy.deepcopy(PLAN)
        k = sorted(broken['bound']['v1_files_sha256'])[0]
        broken['bound']['v1_files_sha256'][k] = '0' * 64
        self.assertFalse(vp.bound_ok(broken))

    def test_the_full_plan_is_three_arms_three_cases_and_has_the_fixed_rules(self):
        self.assertEqual({s['arm'] for s in FULL['queue']}, {'basic', 'onestep', 'full'})
        self.assertEqual({s['fixture_id'] for s in FULL['queue'] if s['kind'] == 'episode'}, set(vp.FULL_CASES))
        self.assertEqual(FULL['queue'][0]['kind'], 'probe')
        self.assertIsNone(FULL['stops']['run_stop_inr'])
        self.assertEqual(FULL['analysis']['main_comparison'], {'arm': 'full', 'against': 'basic', 'metric': 'otif_orders_met'})
        self.assertTrue(FULL['analysis']['no_blended_score'])

    def test_every_arm_has_the_same_model_cap_and_only_full_gets_advisor_room_at_the_shim(self):
        for f in vp.FULL_CASES:
            caps = {a: vp.shim_cap(FULL['world'], a, f) for a in vp.ARMS}
            self.assertEqual(caps['basic'], caps['onestep'])
            self.assertEqual(caps['full'], caps['basic'] + vp.ADVISOR_ALLOWANCE)


def row(model, arm, fixture, repeat, orders=1, units=4, cost=10.0, scored=True, provider_loss=False, kind='episode'):
    return {'kind': kind, 'model': model, 'provider': 'sarvam', 'fixture_id': fixture, 'repeat': repeat, 'arm': arm, 'requests': 20, 'inr': 1.0,
            'row': {'model': model, 'fixture_id': fixture, 'repeat': repeat, 'completed': scored, 'scored': scored, 'provider_loss': provider_loss,
                    'provider_limited': False, 'invalid_actions': 0, 'metrics': {'otif_orders_met': orders, 'on_time_units': units, 'net_cost': cost} if scored else None}}


def rows_for(pairs):
    out = []
    for i, (a, b, c) in enumerate(pairs):
        f = vp.FULL_CASES[i % 3]
        out += [row('m', 'basic', f, i, *a), row('m', 'onestep', f, i, *b), row('m', 'full', f, i, *c)]
    return out


cell = st.tuples(st.integers(0, 2), st.integers(0, 12), st.floats(0, 100, allow_nan=False))
triple = st.tuples(cell, cell, cell)


class TheAnalysis(unittest.TestCase):
    @SLOW
    @given(st.lists(triple, min_size=0, max_size=30))
    def test_decide_and_describe_never_raise_and_leave_no_blended_score(self, pairs):
        rows = rows_for(pairs)
        d = va.decide(rows, FULL)
        va.describe(rows, FULL)
        self.assertIsNone(d['blended_score'])
        self.assertEqual(len(d['comparisons']), 2)

    @SLOW
    @given(st.lists(cell, min_size=4, max_size=30))
    def test_an_arm_against_a_copy_of_itself_never_passes_the_delivery_gate(self, cells):
        rows = rows_for([(c, c, c) for c in cells])
        for comp in va.decide(rows, FULL)['comparisons']:
            self.assertNotEqual(comp['delivery'], 'pass')
            self.assertEqual(comp['otif_orders_met']['mean'], 0.0)

    @SLOW
    @given(st.lists(triple, min_size=3, max_size=20))
    def test_swapping_the_arms_flips_the_sign_of_the_difference(self, pairs):
        fwd = va.paired(rows_for(pairs), 'full', 'basic', 'net_cost')
        back = va.paired(rows_for(pairs), 'basic', 'full', 'net_cost')
        self.assertEqual([round(-x, 9) for x in fwd.get('m', [])], [round(x, 9) for x in back.get('m', [])])

    def test_a_clear_gain_passes_and_the_second_comparison_is_tested_only_after_it(self):
        rows = rows_for([((0, 2, 20.0), (1, 2, 20.0), (2, 2, 20.0))] * 40)
        d = va.decide(rows, FULL)
        self.assertEqual(d['comparisons'][0]['delivery'], 'pass')
        self.assertTrue(d['comparisons'][1]['claimed'])
        flat = va.decide(rows_for([((1, 2, 20.0), (1, 2, 20.0), (1, 2, 20.0))] * 40), FULL)
        self.assertNotEqual(flat['comparisons'][0]['delivery'], 'pass')
        self.assertFalse(flat['comparisons'][1]['claimed'])
        self.assertTrue(flat['comparisons'][1]['delivery'].startswith('not_claimed'))

    def test_guardrails_fail_only_when_clearly_worse(self):
        worse = va.decide(rows_for([((1, 8, 10.0), (1, 8, 10.0), (1, 2, 30.0))] * 40), FULL)['comparisons'][0]['guardrails']
        self.assertEqual(worse, {'units_on_time_share': 'fails', 'net_cost': 'fails'})
        same = va.decide(rows_for([((1, 4, 10.0), (1, 4, 10.0), (1, 4, 10.0))] * 40), FULL)['comparisons'][0]['guardrails']
        self.assertEqual(set(same.values()), {'no_clear_harm_seen'})

    def test_an_unscored_game_counts_zero_orders_and_a_provider_loss_is_dropped(self):
        rows = [row('m', 'basic', 'f', 0, scored=False), row('m', 'full', 'f', 0, orders=1),
                row('m', 'basic', 'f', 1, provider_loss=True, scored=False), row('m', 'full', 'f', 1, orders=1)]
        d = va.paired(rows, 'full', 'basic', 'otif_orders_met')
        self.assertEqual(d, {'m': [1.0]})

    def test_the_description_counts_requests_inr_and_whether_our_count_matches_the_shim(self):
        rows = [row('m', 'full', 's09-sudden-5d', 0, kind='probe'), row('m', 'basic', 's09-sudden-5d', 1)]
        rows[0]['advisor_requests'], rows[0]['advisor_answered'], rows[0]['advisor_inr'] = 2, 2, 1.5
        rows[0]['accounting'] = {'sarvam': {'requests': 20}}
        rows[1]['accounting'] = {'sarvam': {'requests': 19}}
        d = va.describe(rows, FULL)['m']
        self.assertEqual((d['full']['advisor_asked'], d['full']['advisor_answered']), (2, 2))
        self.assertTrue(d['full']['request_count_equals_shim'])
        self.assertFalse(d['basic']['request_count_equals_shim'])


class Fake:
    """Follows the episode contract and appends Sarvam spend to the ledger file, durable only where the driver pushed it."""

    def __init__(self, repo, inr=1.0, crash_at=None):
        self.ledger = Path(repo) / LEDGER_REL
        self.inr, self.crash_at, self.calls = inr, crash_at, []

    def spent(self):
        return BASE + sum(json.loads(x)['inr'] for x in self.ledger.read_text().splitlines() if x.strip())

    def __call__(self, step, budget, translation):
        self.calls.append(dict(step))
        if self.crash_at is not None and len(self.calls) == self.crash_at:
            raise RuntimeError('the container died')
        ok, why = budget.may_start_sarvam_episode(self.spent(), 40)
        if not ok:
            raise bc.BareCheckError(why)
        with open(self.ledger, 'a') as f:
            f.write(json.dumps({'inr': self.inr}) + '\n')
        budget.note_sarvam_requests(20)
        m = {'otif_orders_met': 1, 'on_time_units': 4, 'net_cost': 10.0}
        g = {'model': step['model'], 'fixture_id': step['fixture_id'], 'completed': True, 'scored': True, 'feasible': True, 'replay': True, 'leaks': 0,
             'invalid_actions': 0, 'metrics': m, 'zero_quantity_accepted': 0, 'harness_loss': False, 'provider_loss': False}
        return {'model': step['model'], 'provider': step['provider'], 'fixture_id': step['fixture_id'], 'stop': None, 'requests': 20, 'inr_this_episode': self.inr,
                'probe': dict(GOOD_PROBE, spent_inr=self.inr), 'arm': step['arm'], 'row': g, 'request_bytes': [1000, 2000], 'advisor_requests': 0, 'advisor_inr': 0.0}


def make_run(env, repo, fake, plan, **kw):
    return vr.V1Run(plan, repo=repo, remote=run.Remote(repo), episode_fn=fake, reference_rows=[], ledger_path=Path(repo) / LEDGER_REL,
                    row_fn=lambda r, rep: dict(r['row'], repeat=rep), probe_facts_fn=lambda r: r['probe'], spent_fn=fake.spent, gate_fn=kw.pop('gate_fn', OK_GATE), **kw)


class TheDriver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = Env(self.tmp.name)
        self.repo = self.env.clone()
        self.plan = copy.deepcopy(PLAN)
        self.plan['spend']['ledger_total_at_plan_inr'] = BASE
        self.plan['spend']['allowance_inr'] = bc.allowance_for(BASE)

    def tearDown(self):
        self.tmp.cleanup()

    def claim(self):
        c = json.loads(self.env.origin_file(run.CLAIM_REL))
        return c, json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, c['run_id'])))

    def test_the_trial_runs_its_four_steps_with_their_arms_and_ends_descriptive_with_a_result_file(self):
        fake = Fake(self.repo, inr=3.0)
        out = make_run(self.env, self.repo, fake, self.plan).run()
        self.assertEqual([c['arm'] for c in fake.calls], [s['arm'] for s in self.plan['queue']])
        self.assertEqual(out['verdict'], 'descriptive')
        claim, state = self.claim()
        self.assertEqual(claim['status'], 'finished')
        res = json.loads(self.env.origin_file('%s/%s/result.json' % (run.RUNS_REL, claim['run_id'])))
        self.assertEqual(res['kind'], 'trial')
        self.assertNotIn('decision', res)
        self.assertEqual(set(res['per_model_arm']['glm5.3-flash']), {'basic', 'onestep', 'full'})
        rows = [json.loads(x) for x in self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, claim['run_id'])).splitlines()]
        self.assertTrue(all(r['request_bytes_total'] == 3000 for r in rows))

    def test_the_run_stops_at_inr_40_reports_and_spends_no_more(self):
        fake = Fake(self.repo, inr=15.0)
        with self.assertRaises(run.RunStopped):
            make_run(self.env, self.repo, fake, self.plan).run()
        claim, state = self.claim()
        self.assertNotEqual(claim['status'], 'finished')
        self.assertEqual(round(fake.spent() - BASE), 45)        # three games ran (the last with 10 left of 40); the fourth was refused before spending

    def test_a_crash_resumes_without_repeating_a_finished_step(self):
        fake = Fake(self.repo, inr=1.0, crash_at=3)
        with self.assertRaises(RuntimeError):
            make_run(self.env, self.repo, fake, self.plan).run()
        done_before = len(fake.calls) - 1
        repo2 = self.env.clone()
        fake2 = Fake(repo2, inr=1.0)
        claim, _ = self.claim()
        make_run(self.env, repo2, fake2, self.plan, resume_run_id=claim['run_id'], ack_takeover=True).run()
        self.assertEqual(done_before + len(fake2.calls), len(self.plan['queue']))
        keys = [(c['arm'], c['fixture_id'], c['kind']) for c in fake.calls[:done_before] + fake2.calls]
        self.assertEqual(len(keys), len(set(keys)))

    def test_a_plan_of_another_schema_is_refused_before_anything_starts(self):
        bad = dict(self.plan, schema='pilot-1')
        with self.assertRaises(run.RunStopped):
            make_run(self.env, self.repo, Fake(self.repo), bad)


ROOT = Path(__file__).resolve().parents[1]


class TheCommittedTrialPlan(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        import v1_plan_build
        import v1_run as script
        self.build, self.script = v1_plan_build, script
        saved = dict(gate.PLAN_FILES)            # the gate's list is process-wide: leave it as found, whatever this test registers
        self.addCleanup(lambda: (gate.PLAN_FILES.clear(), gate.PLAN_FILES.update(saved)))

    def committed(self):
        return sorted(gate.CHECK.glob('plan_v1_*.json'))

    def test_every_committed_v1_plan_quotes_its_own_hash_in_its_document(self):
        self.assertTrue(self.committed())
        for path in self.committed():
            plan = json.loads(path.read_text())
            self.assertEqual(plan['plan_sha256'], bc.plan_hash(plan), path.name)
            doc = (ROOT / 'docs' / self.script.PLANS[path.name]).read_text()
            self.assertIn('plan_sha256: `%s`' % plan['plan_sha256'], doc, path.name)

    def test_the_newest_committed_plan_still_matches_the_v1_files_it_recorded(self):
        """Older plans are frozen evidence of what a finished run used and are not edited; the one a next run would start from must match the code as it is."""
        plan = json.loads(self.committed()[-1].read_text())
        self.assertTrue(vp.bound_ok(plan), 'a v1 file changed after the newest plan was written: write the next plan with scripts/v1_plan_build.py and commit it alone')

    def test_registering_adds_only_plans_that_exist_so_no_other_test_meets_a_missing_file(self):
        self.script.register_plans()
        for name in gate.PLAN_FILES:
            self.assertTrue((gate.CHECK / name).is_file(), name)

    def test_the_launch_script_knows_the_committed_plans_refuses_standins_without_the_test_flag_and_adds_the_v1_file_check(self):
        self.script.register_plans()
        self.assertIn('plan_v1_trial_2.json', gate.PLAN_FILES)
        self.assertEqual(self.script.main(['--standin-urls', '{}'], env={}), 2)
        names = [c['name'] for c in self.script.v1_gate({}, PLAN)]
        self.assertIn('v1 files unchanged', names)

    def test_the_document_names_the_stop_and_the_queue(self):
        text = self.build.doc_text(PLAN, 'plan_v1_trial_1.json')
        self.assertIn('plan_sha256: `%s`' % PLAN['plan_sha256'], text)
        self.assertIn('probe', text)
        self.assertIn('40', text)


if __name__ == '__main__':
    unittest.main()
