"""Unseen validation cases for S01 v0.9: generator, checks, private storage and the public replacement case.

Order of importance (CLAUDE.md): property-based, fuzz, end-to-end; example tests last. No browser test: nothing a person
sees in a page changed. Nothing here calls a model. The spec used is a THROWAWAY (tests/support/unseen_demo_spec.py);
the real spec, seed and cases are private and appear nowhere in the repository.
"""
import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import dynamic_verifier_v9 as vf9, unseen_cases_v9 as u
from supplychainworld.agent_runner_v9 import POLICIES_V9, ObservableRunnerV9, replay_v9, scripted_policy_v9
from supplychainworld.dynamic_v9 import opaque_label
from supplychainworld.lineage import PrivateStore
from support.s01_v9 import SCENARIOS_V9
from support.unseen_demo_spec import demo_spec

ROOT = Path(__file__).resolve().parents[1]
SEED = 'throwaway-test-seed-0123456789'
PUBLIC = json.loads((ROOT / 'fixtures/dynamic/v0.9/scenarios.json').read_text())['fixtures']
REPLACEMENT = json.loads((ROOT / 'fixtures/dynamic/v0.9/replacement-cases.json').read_text())['fixtures']
SIGS = u.public_signatures(PUBLIC + REPLACEMENT)
_BUILT = {}


def built():
    """One throwaway set for the whole module (building it runs the real checks and takes a few seconds)."""
    if not _BUILT:
        cases, answers, stats = u.build_set(demo_spec(), SEED, public_sigs=SIGS)
        _BUILT.update(cases=cases, answers=answers, stats=stats)
    return _BUILT['cases'], _BUILT['answers'], _BUILT['stats']


def real_outcome(scenario, horizon, plan):
    r = ObservableRunnerV9(u.make_world(scenario, horizon))
    r.run(u._plan_agent(plan))
    card = r._world.scorecard()
    return card['service']['otif_orders_met'], card['cost']['net_cost']


# ----------------------------------------------------------------------------------------------- property tests
class FastCopyAgreesWithTheRealKernel(unittest.TestCase):
    """The search uses a fast copy of the rules. Any legal purchase plan gives the same orders met and net cost as the
    real kernel driven through the real runner."""

    @settings(max_examples=40, deadline=None)
    @given(pair=SCENARIOS_V9, data=st.data())
    def test_random_plans_score_the_same(self, pair, data):
        scenario, horizon = pair
        sim = u.FastSim(scenario, horizon)
        st_, plan, done = sim.start(), [], False
        for day in range(1, horizon + 1):
            actions = sim.actions(st_, day)
            action = actions[data.draw(st.integers(0, len(actions) - 1), label=f'action day {day}')]
            plan.append(action)
            st_, done = sim.step(st_, day, action)
        self.assertTrue(done)
        self.assertEqual(sim.result(st_), real_outcome(scenario, horizon, plan))
        self.assertEqual(u.play_plan_fast(scenario, horizon, plan), sim.result(st_))

    def test_all_public_cases_match_on_a_sample_of_plans(self):
        for f in PUBLIC + REPLACEMENT:
            levels = u.solve(f['scenario'], f['horizon_days'])
            for met, (cost, plan) in levels.items():
                with self.subTest(case=f['fixture_id'], met=met):
                    self.assertEqual(real_outcome(f['scenario'], f['horizon_days'], plan), (met, cost))


class SearchIsOptimal(unittest.TestCase):
    """No strategy run on the real kernel beats the search: most orders met first, then lowest net cost."""

    @settings(max_examples=25, deadline=None)
    @given(pair=SCENARIOS_V9)
    def test_no_scripted_policy_beats_the_best_found(self, pair):
        scenario, horizon = pair
        try:
            levels = u.solve(scenario, horizon, max_states=60_000)
        except u.SearchTooLarge:
            return
        best = (max(levels), -levels[max(levels)][0])
        for policy in POLICIES_V9:
            r = ObservableRunnerV9(u.make_world(scenario, horizon))
            r.run(scripted_policy_v9(policy))
            card = r._world.scorecard()
            got = (card['service']['otif_orders_met'], -card['cost']['net_cost'])
            self.assertLessEqual(got, best, policy)
            self.assertIn(got[0], levels)
            self.assertLessEqual(levels[got[0]][0], -got[1])

    @settings(max_examples=25, deadline=None)
    @given(pair=SCENARIOS_V9)
    def test_every_reported_plan_is_legal_and_scores_what_is_claimed(self, pair):
        scenario, horizon = pair
        try:
            levels = u.solve(scenario, horizon, max_states=60_000)
        except u.SearchTooLarge:
            return
        for met, (cost, plan) in levels.items():
            self.assertEqual(u.play_plan_fast(scenario, horizon, plan), (met, cost))


class GeneratedSetProperties(unittest.TestCase):
    def test_every_accepted_case_meets_every_acceptance_check(self):
        cases, answers, _ = built()
        self.assertEqual(len(cases), 4)
        keys = set()
        for c in cases:
            with self.subTest(case=c['case_id']):
                a = answers[c['case_id']]
                sc, h = c['scenario'], c['horizon_days']
                n = len(sc['orders'])
                self.assertEqual(a['best_orders_met'], n)                       # winnable
                self.assertGreaterEqual(len(a['levels']), u.MIN_LEVELS)          # room to improve
                self.assertTrue(all(o < n for o, _c in a['battery'].values()))   # no simple strategy wins
                self.assertNotIn(a['signature'], SIGS)                           # a different kind
                self.assertEqual(sc['scenario_id'], opaque_label(sc))
                played = u.run_plan(sc, h, [tuple(x) for x in a['best_plan']])
                self.assertTrue(played['complete'] and played['feasible'] and played['replay_ok'] and not played['leaks'])
                self.assertEqual(played['refused'], 0)
                self.assertEqual((played['otif'], played['net_cost']), (n, a['best_net_cost']))
                keys.add(u.business_key(sc))
        self.assertEqual(len(keys), len(cases))

    def test_same_spec_and_seed_give_the_same_set_and_a_new_seed_a_different_one(self):
        cases, _a, _s = built()
        again, _a2, _s2 = u.build_set(demo_spec(), SEED, public_sigs=SIGS)
        self.assertEqual(cases, again)
        other, _a3, _s3 = u.build_set(demo_spec(count=1), 'another-throwaway-seed-9876543210', public_sigs=SIGS)
        self.assertNotEqual({c['case_id'] for c in cases}, {c['case_id'] for c in other})

    def test_the_fingerprint_is_keyed_order_free_and_sensitive_to_any_change(self):
        cases, _a, _s = built()
        f = u.set_fingerprint(cases, SEED)
        self.assertRegex(f, r'^[0-9a-f]{64}$')
        self.assertEqual(f, u.set_fingerprint(list(reversed(cases)), SEED))
        self.assertNotEqual(f, u.set_fingerprint(cases, SEED + 'x'))
        changed = deepcopy(cases)
        changed[0]['scenario']['recovery_budget'] += 1
        self.assertNotEqual(f, u.set_fingerprint(changed, SEED))
        self.assertNotEqual(f, u.set_fingerprint(cases[:-1], SEED))

    @settings(max_examples=30, deadline=None)
    @given(pair=SCENARIOS_V9)
    def test_kind_signature_ignores_numbers_and_the_hidden_outcome(self, pair):
        scenario, _h = pair
        plan = [(0, 0)]
        twin = deepcopy(scenario)
        twin['delay_outcome'], twin['delayed_arrival_day'] = ('none', None) if scenario['delay_outcome'] == 'delay' else \
            ('delay', scenario['primary_promised_day'] + 2)
        twin['recovery_budget'] += 5
        twin['orders'][0]['quantity'] += 1
        self.assertEqual(u.kind_signature(scenario, plan), u.kind_signature(twin, plan))
        self.assertEqual(u.business_key(scenario) == u.business_key(twin), False)  # the numbers changed


# --------------------------------------------------------------------------------------------------- fuzz tests
JSONISH = st.recursive(st.none() | st.booleans() | st.integers(-10 ** 9, 10 ** 9) | st.text(max_size=8),
                       lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=8), c, max_size=4), max_leaves=12)


class Fuzz(unittest.TestCase):
    @settings(max_examples=150, deadline=None)
    @given(spec=JSONISH)
    def test_garbage_specs_are_refused_cleanly(self, spec):
        with self.assertRaises(u.SpecError):
            u.validate_spec(spec)

    @settings(max_examples=120, deadline=None)
    @given(data=st.data())
    def test_one_broken_field_in_a_good_spec_is_refused_and_the_spec_is_untouched(self, data):
        spec = demo_spec()
        before = deepcopy(spec)
        kind = spec['kinds'][0]
        target = data.draw(st.sampled_from(['kind_key', 'knob_missing', 'knob_empty', 'knob_type', 'count', 'card_key', 'dup_name']))
        if target == 'kind_key':
            kind['extra'] = 1
        elif target == 'knob_missing':
            del kind['knobs'][data.draw(st.sampled_from(sorted(kind['knobs'])))]
        elif target == 'knob_empty':
            kind['knobs'][data.draw(st.sampled_from(sorted(k for k in kind['knobs'] if k not in ('expedite', 'alternate'))))] = []
        elif target == 'knob_type':
            kind['knobs']['horizon'] = data.draw(st.sampled_from([5, 'x', None, 1.5]))
        elif target == 'count':
            kind['count'] = data.draw(st.sampled_from([0, -1, 51, 10 ** 9, 1.5, True, None, '2']))
        elif target == 'card_key':
            del kind['knobs']['expedite']['rows']
        else:
            spec['kinds'][1]['name'] = kind['name']
        broken = deepcopy(spec)
        with self.assertRaises(u.SpecError):
            u.validate_spec(broken)
        self.assertEqual(spec, broken)
        self.assertNotEqual(spec, before)

    @settings(max_examples=150, deadline=None)
    @given(scenario=JSONISH, horizon=st.one_of(st.integers(-5, 40), st.none(), st.text(max_size=3)))
    def test_garbage_scenarios_are_rejected_without_a_crash(self, scenario, horizon):
        ok, reasons, answer = u.check_case(scenario, horizon)
        self.assertFalse(ok)
        self.assertTrue(reasons)
        self.assertIsNone(answer)

    @settings(max_examples=40, deadline=None)
    @given(pair=SCENARIOS_V9, data=st.data())
    def test_one_field_pushed_to_an_extreme_is_rejected_or_checked_never_a_crash(self, pair, data):
        scenario, horizon = deepcopy(pair[0]), pair[1]
        field = data.draw(st.sampled_from(['recovery_budget', 'alternate_max_units', 'primary_quantity', 'daily_capacity',
                                           'opening_components', 'base_unit_cost', 'notice_day', 'primary_promised_day']))
        scenario[field] = data.draw(st.sampled_from([0, -1, 10 ** 6, 10 ** 12, 1.5, None, 'x', True]))
        scenario['scenario_id'] = opaque_label(scenario) if isinstance(scenario.get('orders'), list) else scenario['scenario_id']
        try:
            ok, reasons, answer = u.check_case(scenario, horizon)
        except u.SearchTooLarge:                                                      # must be handled inside check_case
            self.fail('SearchTooLarge escaped check_case')
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(reasons, list)

    def test_a_search_that_is_too_large_is_rejected_not_guessed(self):
        f = PUBLIC[1]
        with self.assertRaises(u.SearchTooLarge):
            u.solve(f['scenario'], f['horizon_days'], max_states=10)

    @settings(max_examples=60, deadline=None)
    @given(seed=st.one_of(st.text(max_size=15), st.none(), st.integers(), st.binary(max_size=20)))
    def test_a_weak_or_wrong_type_seed_is_refused(self, seed):
        with self.assertRaises(u.SpecError):
            u.set_fingerprint([], seed)
        with self.assertRaises(u.SpecError):
            u.build_set(demo_spec(count=1), seed)

    def test_a_spec_that_cannot_produce_enough_cases_fails_loudly(self):
        spec = demo_spec(count=1)
        spec['kinds'][0]['knobs']['recovery_budget'] = [0]
        with self.assertRaises(u.SpecError):
            u.build_set(spec, SEED, public_sigs=SIGS, max_attempts=3)

    def test_a_tampered_plan_is_caught_by_the_replay_checks(self):
        cases, answers, _ = built()
        c = cases[0]
        good = [tuple(x) for x in answers[c['case_id']]['best_plan']]
        bad = [(0, 0)] * len(good)
        self.assertNotEqual(u.run_plan(c['scenario'], c['horizon_days'], bad)['otif'], len(c['scenario']['orders']))
        self.assertIsNone(u.play_plan_fast(c['scenario'], c['horizon_days'], [(99, 99)] + good[1:]))


# ------------------------------------------------------------------------------------------ private store and CLI
class PrivateStoreAndCli(unittest.TestCase):
    def _run(self, *args, seed=SEED):
        env = {**os.environ, 'SCW_TEST_SEED': seed}
        return subprocess.run([sys.executable, str(ROOT / 'scripts/build_unseen_cases.py'), *args], capture_output=True,
                              text=True, env=env, timeout=600)

    def test_end_to_end_build_verify_replay_and_nothing_leaks_to_output_or_the_repository(self):
        before = subprocess.run(['git', 'status', '--porcelain', '--ignored'], cwd=ROOT, capture_output=True, text=True).stdout
        with tempfile.TemporaryDirectory(prefix='scw-unseen-test-') as tmp:
            out = str(Path(tmp) / 'store')
            done = self._run('build', '--demo', '--seed-env', 'SCW_TEST_SEED', '--out', out)
            self.assertEqual(done.returncode, 0, done.stderr)
            report = json.loads(done.stdout)
            self.assertEqual(set(report), {'schema', 'cases', 'kinds', 'winnable', 'every_case_checked', 'fingerprint',
                                           'candidates_tried', 'candidates_rejected'})
            self.assertEqual((report['cases'], report['kinds'], report['winnable']), (4, 2, 4))
            store = PrivateStore(out, ROOT)
            cases, answers = u.load_private(store)
            self.assertEqual(report['fingerprint'], u.set_fingerprint(cases, SEED))
            # nothing about a case reached stdout or stderr
            secrets = [c['case_id'] for c in cases] + [c['scenario']['scenario_id'] for c in cases] + \
                [o['order_id'] + '"' for c in cases for o in c['scenario']['orders']] + ['best_plan', 'battery', 'levels', 'demo-a']
            for text in (done.stdout, done.stderr):
                for s in secrets:
                    self.assertNotIn(s, text)
            # files are private
            for f in Path(out).iterdir():
                self.assertEqual(f.stat().st_mode & 0o777, 0o600)
            self.assertEqual(Path(out).stat().st_mode & 0o777, 0o700)
            # verify recomputes the same fingerprint; a wrong seed does not match
            ok = self._run('verify', '--seed-env', 'SCW_TEST_SEED', '--out', out)
            self.assertEqual(json.loads(ok.stdout)['fingerprint'], report['fingerprint'])
            wrong = self._run('verify', '--seed-env', 'SCW_TEST_SEED', '--out', out, seed='a-different-seed-0123456789')
            self.assertNotEqual(json.loads(wrong.stdout)['fingerprint'], report['fingerprint'])
            # the stored set is playable end to end through the real runner, checker and replay
            for c in cases:
                a = answers[c['case_id']]
                played = u.run_plan(c['scenario'], c['horizon_days'], [tuple(x) for x in a['best_plan']])
                self.assertTrue(played['feasible'] and played['replay_ok'])
            # a second build into the same place is refused and changes nothing
            again = self._run('build', '--demo', '--seed-env', 'SCW_TEST_SEED', '--out', out)
            self.assertEqual(again.returncode, 2)
            self.assertEqual(u.verify_private(store, SEED)['fingerprint'], report['fingerprint'])
        after = subprocess.run(['git', 'status', '--porcelain', '--ignored'], cwd=ROOT, capture_output=True, text=True).stdout
        self.assertEqual(before, after)

    def test_the_cli_refuses_a_store_spec_or_seed_it_should_not_take(self):
        inside = str(ROOT / 'tmp-unseen-test')
        self.assertEqual(self._run('build', '--demo', '--seed-env', 'SCW_TEST_SEED', '--out', inside).returncode, 2)
        self.assertFalse(Path(inside).exists())
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / 's')
            self.assertEqual(self._run('build', '--demo', '--seed-env', 'NO_SUCH_VAR_XYZ', '--out', out).returncode, 2)
            self.assertEqual(self._run('build', '--demo', '--seed-env', 'SCW_TEST_SEED', '--out', out, seed='short').returncode, 2)
            self.assertEqual(self._run('build', '--seed-env', 'SCW_TEST_SEED', '--out', out).returncode, 2)     # no spec
            spec_in_repo = ROOT / 'tests/support/unseen_demo_spec.py'
            self.assertEqual(self._run('build', '--spec', str(spec_in_repo), '--seed-env', 'SCW_TEST_SEED', '--out', out).returncode, 2)
            self.assertFalse(Path(out).exists() and any(Path(out).iterdir()))

    def test_the_store_itself_refuses_paths_inside_the_repository_and_traversal(self):
        with self.assertRaises(ValueError):
            PrivateStore(ROOT / 'sealed-unseen', ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            store = PrivateStore(tmp, ROOT)
            for key in ('../x', 'a/b', '', '.hidden'):
                with self.assertRaises(ValueError):
                    store.write(key, {})


class SpecFromSeed(unittest.TestCase):
    @settings(max_examples=40, deadline=None)
    @given(seed=st.text(min_size=16, max_size=40))
    def test_the_spec_is_valid_and_fixed_by_the_seed(self, seed):
        spec = u.random_spec(seed)
        self.assertEqual(u.validate_spec(spec), spec)
        self.assertEqual(spec, u.random_spec(seed))
        self.assertNotEqual(spec, u.random_spec(seed + 'x'))

    def test_a_seed_only_set_builds_and_every_case_is_winnable(self):
        cases, answers, _ = u.build_set(u.random_spec(SEED, kinds=2, per_kind=1), SEED, public_sigs=SIGS)
        self.assertEqual(len(cases), 2)
        for c in cases:
            self.assertEqual(answers[c['case_id']]['best_orders_met'], len(c['scenario']['orders']))


class PublicReportLeaksNothing(unittest.TestCase):
    def test_the_public_report_holds_only_counts_and_the_fingerprint(self):
        cases, answers, stats = built()
        report = u.public_report(cases, answers, SEED, stats)
        text = json.dumps(report)
        for c in cases:
            for s in (c['case_id'], c['scenario']['scenario_id'], c['kind']):
                self.assertNotIn(s, text)
        self.assertEqual(report['cases'], 4)
        self.assertTrue(all(isinstance(v, (int, str, bool)) for v in report.values()))

    def test_no_view_an_agent_sees_leaks_the_hidden_parts_of_a_case(self):
        cases, answers, _ = built()
        for c in cases:
            with self.subTest(case=c['case_id']):
                r = ObservableRunnerV9(u.make_world(c['scenario'], c['horizon_days']))
                transcript = r.run(scripted_policy_v9('alternate_on_alert'))
                views = [transcript['initial']['view']] + [a['view_before'] for a in transcript['attempts']]
                self.assertEqual(vf9.check_observations_for_leaks(c['scenario'], [
                    {'state': v['state'], 'rules': v['rules'], 'lateness_cost': v['lateness_cost'],
                     'last_outcome': v['last_outcome']} for v in views]), [])
                blob = json.dumps(views)
                self.assertNotIn(u.business_key(c['scenario']), blob)
                self.assertNotIn(c['case_id'], blob)


class VerifierStaysIndependent(unittest.TestCase):
    def test_no_checker_module_imports_the_search_or_generator(self):
        for path in (ROOT / 'src/supplychainworld').glob('dynamic_verifier*.py'):
            tree = ast.parse(path.read_text())
            names = [n.module or '' for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)] + \
                    [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
            self.assertFalse([n for n in names if 'unseen_cases' in n], path.name)


# ------------------------------------------------------------------------------ the public replacement case (examples)
class ReplacementCase(unittest.TestCase):
    OLD = next(f for f in PUBLIC if f['fixture_id'] == 's09-alt-cheaper-10d')
    NEW = REPLACEMENT[0]

    def test_the_old_case_is_unwinnable_and_is_left_exactly_as_it_was(self):
        levels = u.solve(self.OLD['scenario'], self.OLD['horizon_days'])
        self.assertEqual(list(levels), [0])                                   # no plan meets the order
        old_script = subprocess.run([sys.executable, str(ROOT / 'scripts/generate_fixtures_v09.py'), '--check'], capture_output=True)
        self.assertEqual(old_script.returncode, 0)                            # v0.9 scenarios.json untouched

    def test_the_generator_output_matches_the_committed_file(self):
        done = subprocess.run([sys.executable, str(ROOT / 'scripts/generate_replacement_case_v09.py'), '--check'], capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_new_case_differs_from_the_old_only_in_the_alternate_lead_time(self):
        old, new = deepcopy(self.OLD['scenario']), deepcopy(self.NEW['scenario'])
        self.assertNotEqual(old['alternate_card'], new['alternate_card'])
        for s in (old, new):
            s.pop('alternate_card')
            s.pop('scenario_id')
        self.assertEqual(old, new)
        self.assertEqual(self.NEW['replaces'], self.OLD['fixture_id'])
        self.assertEqual(self.NEW['scenario']['scenario_id'], opaque_label(self.NEW['scenario']))

    def test_the_new_case_is_winnable_through_the_real_runner_checker_and_replay(self):
        f = self.NEW
        levels = u.solve(f['scenario'], f['horizon_days'])
        top, cost, plan = u.best_outcome(levels)
        self.assertEqual((top, cost), (1, 24))
        played = u.run_plan(f['scenario'], f['horizon_days'], plan)
        self.assertTrue(played['complete'] and played['feasible'] and played['replay_ok'] and not played['leaks'])
        self.assertEqual(played['refused'], 0)
        self.assertEqual(played['otif'], 1)

    def test_the_new_case_still_tells_a_good_decision_from_a_bad_one(self):
        battery = u.simple_battery(self.NEW['scenario'], self.NEW['horizon_days'])
        self.assertEqual(battery['maintain'][0], 0)
        self.assertEqual(battery['expedite_on_alert'][0], 0)                  # expediting is too late, as in the old case
        self.assertEqual(battery['alternate_on_alert'][0], 1)
        self.assertGreater(battery['combo_on_alert'][1], battery['alternate_on_alert'][1])


if __name__ == '__main__':
    unittest.main()
