"""S01 v0.7: fixtures, generators, independence of the checker, equivalence with v0.6 and pinned examples.

Property and fuzz coverage is in test_s01_v7_property.py, test_s01_v7_quantity_property.py,
test_s01_v7_observations_property.py and test_s01_v7_fuzz.py; the demonstration packet in test_s01_v7_e2e.py.
"""
import ast
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path

import support  # noqa: F401
from supplychainworld import dynamic_demo_v6 as demo6
from supplychainworld import dynamic_demo_v7 as demo
from supplychainworld import dynamic_verifier_v7 as dv7
from supplychainworld.agent_runner_v6 import ObservableRunnerV6, scripted_policy_v6
from supplychainworld.agent_runner_v7 import POLICIES_V7, ObservableRunnerV7, scripted_policy_v7
from supplychainworld.dynamic_v5 import LABEL_PATTERN, opaque_label
from supplychainworld.dynamic_v7 import OperationalWorldV7, ScenarioV7

ROOT = Path(__file__).resolve().parents[1]
V6 = {f['fixture_id']: f for f in demo6.load_fixtures()}
V7 = {f['fixture_id']: f for f in demo.load_fixtures()}


def imports_of(path):
    out = set()
    for node in ast.walk(ast.parse(Path(path).read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out |= {('.' * node.level) + (node.module or '') + ':' + a.name for a in node.names}
    return out


class FixtureTests(unittest.TestCase):
    def test_five_scenarios_with_the_v06_numbers_and_the_same_opaque_labels(self):
        self.assertEqual(len(V7), 5)
        for fid, f in V7.items():
            old = V6[fid.replace('s07-', 's06-')]
            self.assertEqual(f['scenario'], old['scenario'])
            self.assertRegex(f['scenario']['scenario_id'], LABEL_PATTERN)
            self.assertEqual(f['scenario']['scenario_id'], opaque_label(f['scenario']))
            self.assertEqual((f['horizon_days'], f['disruption_class']), (old['horizon_days'], old['disruption_class']))

    def test_the_hand_ledgers_are_the_v06_ledgers_because_no_valid_outcome_changed(self):
        old = json.loads((ROOT / 'fixtures/dynamic/v0.6/hand-ledgers.json').read_text())['fixtures']
        new = demo.load_hand()
        self.assertEqual({k.replace('s06-', 's07-'): v for k, v in old.items()}, new)

    def test_fixtures_and_hand_ledgers_equal_their_generators_output(self):
        for script in ('generate_fixtures_v07.py', 'generate_hand_ledgers_v07.py'):
            done = subprocess.run([sys.executable, str(ROOT / 'scripts' / script), '--check'], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_generators_import_nothing_from_the_project(self):
        for script in ('generate_fixtures_v07.py', 'generate_hand_ledgers_v07.py'):
            for name in imports_of(ROOT / 'scripts' / script):
                self.assertNotIn('supplychainworld', name, script)

    def test_the_hand_ledgers_cover_25_episodes(self):
        hand = demo.load_hand()
        self.assertEqual(sorted(hand), sorted(V7))
        self.assertEqual(sum(len(v) for v in hand.values()), 25)


class CheckerIsIndependent(unittest.TestCase):
    def test_the_v07_checker_imports_only_the_standard_library_and_earlier_checkers(self):
        names = imports_of(ROOT / 'src/supplychainworld/dynamic_verifier_v7.py')
        self.assertEqual(names, {'copy:deepcopy', '.:dynamic_verifier_v4', '.:dynamic_verifier_v5', '.:dynamic_verifier_v6'})

    def test_the_checker_modules_it_builds_on_do_not_import_the_simulator_either(self):
        self.assertEqual(imports_of(ROOT / 'src/supplychainworld/dynamic_verifier_v4.py'), {'dataclasses:dataclass', 'dataclasses:field'})
        self.assertEqual(imports_of(ROOT / 'src/supplychainworld/dynamic_verifier_v5.py'),
                         {'hashlib', 'json', '.:dynamic_verifier_v4'})
        self.assertEqual(imports_of(ROOT / 'src/supplychainworld/dynamic_verifier_v6.py'),
                         {'hashlib', '.:dynamic_verifier_v4', '.:dynamic_verifier_v5'})

    def test_no_simulator_runner_or_policy_name_appears_in_the_checker_source(self):
        text = (ROOT / 'src/supplychainworld/dynamic_verifier_v7.py').read_text()
        for needle in ('dynamic_v7', 'agent_runner', 'OperationalWorld', 'ObservableRunner', 'scripted_policy', 'dynamic_demo'):
            self.assertNotIn(needle, text)

    def test_no_simulator_runner_or_policy_module_is_loaded_by_importing_the_checker_alone(self):
        code = ('import sys; import supplychainworld.dynamic_verifier_v7; '
                'import re; bad=[m for m in sys.modules if m.startswith("supplychainworld.") and (re.search(r"dynamic_v\\d", m) '
                'or any(k in m for k in ("agent_runner", "baselines", "environment", "solvers")) or m.endswith(".dynamic"))]; print(bad)')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                              env={'PYTHONPATH': str(ROOT / 'src'), 'PATH': '/usr/bin:/bin:/usr/local/bin'})
        self.assertEqual(done.stdout.strip(), '[]', done.stderr)

    def _sabotaged(self, fid, policy, hook):
        """A world with a wrong rule still self-reports a scorecard; the checker derives its own from the commands."""
        f = V7[fid]

        class Wrong(OperationalWorldV7):
            def close_day(self):
                r = super().close_day()
                hook(self)
                return r
        w = Wrong(f['horizon_days'], scenario=ScenarioV7(**f['scenario']))
        ObservableRunnerV7(w).run(scripted_policy_v7(policy))
        return dv7.verify_episode(f['scenario'], w.history(), horizon_days=f['horizon_days'], scorecard=w.scorecard())

    def test_a_simulator_that_breaks_a_rule_is_caught_not_trusted(self):
        def extra_penalty(w):
            w._s['penalties'] += 1

        def conjured_component(w):
            w._s['component_on_hand'] += 1

        def lost_goods(w):
            w._s['delivered_total'] += 1
        for name, hook in (('extra penalty', extra_penalty), ('conjured component', conjured_component),
                           ('goods delivered from nowhere', lost_goods)):
            with self.subTest(sabotage=name):
                report = self._sabotaged('s07-multitier-cancel-10d', 'maintain', hook)
                self.assertTrue(report.violations)


class BaselinesAreUnchanged(unittest.TestCase):
    """The changes must not alter the outcome of valid play: the five scripted baselines give the same metrics on
    v0.7 as on v0.6 for all five fixtures (the only field that differs is the scorecard schema label)."""

    def test_same_scorecard_state_and_history_kinds_as_v06_for_all_25_episodes(self):
        for fid, f7 in V7.items():
            f6 = V6[fid.replace('s07-', 's06-')]
            for policy in POLICIES_V7:
                with self.subTest(fixture=fid, policy=policy):
                    a = ObservableRunnerV6(demo6.factory(f6)()).run(scripted_policy_v6(policy))
                    b = ObservableRunnerV7(demo.factory(f7)()).run(scripted_policy_v7(policy))
                    self.assertEqual({k: v for k, v in a['scorecard'].items() if k != 'schema'},
                                     {k: v for k, v in b['scorecard'].items() if k != 'schema'})
                    self.assertEqual(a['scorecard']['schema'], 'dyn-scorecard-6')
                    self.assertEqual(b['scorecard']['schema'], 'dyn-scorecard-7')
                    fa, fb = deepcopy(a['final_state']), deepcopy(b['final_state'])
                    for s in (fa, fb):
                        s.pop('schema_version'), s.pop('runtime_version')
                    self.assertEqual(fa, fb)


class ExamplesTests(unittest.TestCase):
    def test_the_scenario_class_accepts_only_version_7_and_the_opaque_label(self):
        sc = deepcopy(V7['s07-sudden-5d']['scenario'])
        ScenarioV7(**sc)
        ScenarioV7(**dict(sc, schema_version='7.0', runtime_version='7.0'))
        for bad in ('6.0', '5.0', 7):
            with self.assertRaises(ValueError):
                ScenarioV7(**dict(sc, schema_version=bad))
        with self.assertRaises(ValueError):
            ScenarioV7(**dict(sc, scenario_id='s07-sudden-5d'))

    def test_state_carries_the_7_0_version_fields_and_the_scorecard_schema(self):
        w = demo.factory(V7['s07-sudden-5d'])()
        s = w.snapshot()
        self.assertEqual((s['schema_version'], s['runtime_version']), ('7.0', '7.0'))
        for _ in range(5):
            w.close_day()
        self.assertEqual(w.scorecard()['schema'], 'dyn-scorecard-7')

    def test_the_v07_conventions_carry_the_v06_ones_and_three_new_sentences(self):
        block = ObservableRunnerV7(demo.factory(V7['s07-multitier-cancel-10d'])()).view()['rules']['conventions']
        old = ObservableRunnerV6(demo6.factory(V6['s06-multitier-cancel-10d'])()).view()['rules']['conventions']
        for k, sentence in old['statements'].items():
            self.assertEqual(block['statements'][k], sentence)
        self.assertEqual(set(block['statements']) - set(old['statements']),
                         {'lateness_line', 'quantities_above_zero', 'changes_only_observations'})
        self.assertEqual(block['parameters']['minimum_quantity'], 1)

    def test_a_pinned_lateness_line_hand_worked(self):
        """s07-multitier-cancel-10d day 1: K1 is 8 units at USD 6 per undelivered unit (fixed, once, cap 20 percent of
        8 x value); S1 is 8 units, 150 basis points of value per day, cap 20 percent. Worked by hand from the terms."""
        f = V7['s07-multitier-cancel-10d']
        orders = {o['order_id']: o for o in f['scenario']['orders']}
        line = ObservableRunnerV7(demo.factory(f)()).view()['lateness_cost']
        k, s = orders['K1'], orders['S1']
        want = [{'order_id': 'K1', 'undelivered_units': 8, 'penalty_per_day_late_usd': 8 * k['penalty_rate'],
                 'charged': 'once, at the close of the due day', 'penalty_cap_usd': 8 * k['unit_value'] * k['penalty_cap_pct'] // 100},
                {'order_id': 'S1', 'undelivered_units': 8,
                 'penalty_per_day_late_usd': 8 * s['unit_value'] * s['penalty_rate'] // 10000,
                 'charged': 'each day short, from the due day on', 'penalty_cap_usd': 8 * s['unit_value'] * s['penalty_cap_pct'] // 100}]
        self.assertEqual(line['orders'], want)
        self.assertEqual(dv7.expected_lateness_line(f['scenario'], ObservableRunnerV7(demo.factory(f)()).view()['state']), want)


if __name__ == '__main__':
    unittest.main()
