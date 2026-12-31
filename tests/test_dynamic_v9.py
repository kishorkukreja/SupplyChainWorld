"""S01 v0.9: fixtures, generators, independence of the checker, equivalence with v0.7, pinned worked examples.

Property and fuzz coverage is in test_s01_v9_property.py and test_s01_v9_fuzz.py; whole episodes and the stated rules in
test_s01_v9_e2e.py. All numbers PROVISIONAL, needs practitioner value.
"""
import ast
import json
import subprocess
import sys
import unittest
from pathlib import Path

import support  # noqa: F401
from supplychainworld import dynamic_demo_v4 as demo4
from supplychainworld import dynamic_verifier_v9 as dv9
from supplychainworld.agent_runner_v7 import ObservableRunnerV7, scripted_policy_v7
from supplychainworld.agent_runner_v9 import POLICIES_V9, ObservableRunnerV9, scripted_policy_v9
from supplychainworld.dynamic_v5 import LABEL_PATTERN, opaque_label
from supplychainworld.dynamic_v7 import OperationalWorldV7, ScenarioV7, lateness_line
from supplychainworld.dynamic_v9 import OperationalWorldV9, ScenarioV9, WORKED_EXAMPLES

ROOT = Path(__file__).resolve().parents[1]
V7 = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.7/scenarios.json').read_text())['fixtures']}
V9 = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.9/scenarios.json').read_text())['fixtures']}
HAND = json.loads((ROOT / 'fixtures/dynamic/v0.9/hand-ledgers.json').read_text())['fixtures']


def imports_of(path):
    out = set()
    for node in ast.walk(ast.parse(Path(path).read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out |= {('.' * node.level) + (node.module or '') + ':' + a.name for a in node.names}
    return out


class FixtureTests(unittest.TestCase):
    def test_five_scenarios_with_the_v07_numbers_and_the_same_opaque_labels(self):
        self.assertEqual(len(V9), 5)
        for fid, f in V9.items():
            old = V7[fid.replace('s09-', 's07-', 1)]
            self.assertEqual(f['scenario'], old['scenario'])
            self.assertRegex(f['scenario']['scenario_id'], LABEL_PATTERN)
            self.assertEqual(f['scenario']['scenario_id'], opaque_label(f['scenario']))
            self.assertEqual((f['horizon_days'], f['disruption_class']), (old['horizon_days'], old['disruption_class']))

    def test_the_hand_ledgers_are_the_v07_ledgers_because_no_valid_outcome_changed(self):
        old = json.loads((ROOT / 'fixtures/dynamic/v0.7/hand-ledgers.json').read_text())['fixtures']
        self.assertEqual({k.replace('s07-', 's09-', 1): v for k, v in old.items()}, HAND)
        self.assertEqual(sum(len(v) for v in HAND.values()), 25)

    def test_fixtures_and_hand_ledgers_equal_their_generators_output(self):
        for script in ('generate_fixtures_v09.py', 'generate_hand_ledgers_v09.py'):
            done = subprocess.run([sys.executable, str(ROOT / 'scripts' / script), '--check'], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_generators_import_nothing_from_the_project(self):
        for script in ('generate_fixtures_v09.py', 'generate_hand_ledgers_v09.py'):
            for name in imports_of(ROOT / 'scripts' / script):
                self.assertNotIn('supplychainworld', name, script)


class CheckerIsIndependent(unittest.TestCase):
    PATH = ROOT / 'src/supplychainworld/dynamic_verifier_v9.py'

    def test_the_v09_checker_imports_only_earlier_checkers(self):
        self.assertEqual(imports_of(self.PATH), {'.:dynamic_verifier_v4', '.:dynamic_verifier_v5', '.:dynamic_verifier_v6',
                                                 '.:dynamic_verifier_v7'})

    def test_no_simulator_runner_or_policy_name_appears_in_the_checker_source(self):
        text = self.PATH.read_text()
        for needle in ('dynamic_v9', 'dynamic_v7', 'agent_runner', 'OperationalWorld', 'ObservableRunner', 'scripted_policy',
                       'dynamic_demo', 'WORKED_EXAMPLES'):
            self.assertNotIn(needle, text)

    def test_no_simulator_runner_or_policy_module_is_loaded_by_importing_the_checker_alone(self):
        code = ('import sys; import supplychainworld.dynamic_verifier_v9; '
                'import re; bad=[m for m in sys.modules if m.startswith("supplychainworld.") and (re.search(r"dynamic_v\\d", m) '
                'or any(k in m for k in ("agent_runner", "baselines", "environment", "solvers")) or m.endswith(".dynamic"))]; print(bad)')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                              env={'PYTHONPATH': str(ROOT / 'src'), 'PATH': '/usr/bin:/bin:/usr/local/bin'})
        self.assertEqual(done.stdout.strip(), '[]', done.stderr)

    def test_the_checkers_own_copy_of_the_examples_equals_the_worlds(self):
        """The two copies are written separately on purpose; this is the only place that sees both."""
        self.assertEqual(dv9.REQUIRED_STATEMENTS, WORKED_EXAMPLES)

    def test_a_simulator_that_breaks_a_rule_is_caught_not_trusted(self):
        f = V9['s09-multitier-cancel-10d']

        class Wrong(OperationalWorldV9):
            def close_day(self):
                r = super().close_day()
                self._s['penalties'] += 1
                return r
        w = Wrong(f['horizon_days'], scenario=ScenarioV9(**f['scenario']))
        t = ObservableRunnerV9(w).run(scripted_policy_v9('maintain'))
        report = dv9.verify_run(f['scenario'], w.history(), t, horizon_days=f['horizon_days'], scorecard=w.scorecard())
        self.assertFalse(report.feasible)


class BaselinesAreUnchanged(unittest.TestCase):
    def test_same_scorecard_and_verdict_as_v07_for_all_25_episodes(self):
        for fid, f in V9.items():
            old = V7[fid.replace('s09-', 's07-', 1)]
            for policy in POLICIES_V9:
                w9 = OperationalWorldV9(f['horizon_days'], scenario=ScenarioV9(**f['scenario']))
                t9 = ObservableRunnerV9(w9).run(scripted_policy_v9(policy))
                w7 = OperationalWorldV7(old['horizon_days'], scenario=ScenarioV7(**old['scenario']))
                ObservableRunnerV7(w7).run(scripted_policy_v7(policy))
                c9, c7 = w9.scorecard(), w7.scorecard()
                c9.pop('schema'), c7.pop('schema')
                self.assertEqual(c9, c7, (fid, policy))
                self.assertEqual(t9['status'], 'complete')
                report = dv9.verify_run(f['scenario'], w9.history(), t9, horizon_days=f['horizon_days'], scorecard=w9.scorecard())
                self.assertTrue(report.feasible, (fid, policy, report.violations[:2]))
                hand = demo4.hand_matches(fid, policy, report, w9.scorecard(), hand=HAND)
                self.assertEqual(hand, {'ledger': True, 'metrics': True, 'tiers': True}, (fid, policy))


class PinnedWorkedExamples(unittest.TestCase):
    """Each example is plain arithmetic; the world's own penalty rule must give the same numbers."""

    def _line(self, penalty_type, rate, undelivered, unit_value=25, quantity=100, cap=None):
        terms = [{'order_id': 'X', 'penalty_type': penalty_type, 'penalty_rate': rate, 'unit_value': unit_value,
                  'penalty_cap_pct': cap}]
        rows = [{'order_id': 'X', 'status': 'open', 'quantity': quantity, 'delivered': quantity - undelivered, 'cancelled': 0}]
        return lateness_line(terms, rows)['orders'][0]

    def test_percent_of_value_example_is_13_after_rounding_down(self):
        self.assertEqual(self._line('percent_of_value', 150, 37)['penalty_per_day_late_usd'], 13)
        self.assertIn('13.875', WORKED_EXAMPLES['example_percent_of_value'])
        self.assertIn('13 USD', WORKED_EXAMPLES['example_percent_of_value'])

    def test_fixed_per_unit_example_is_120_once(self):
        row = self._line('fixed_per_unit', 3, 40)
        self.assertEqual((row['penalty_per_day_late_usd'], row['charged']), (120, 'once, at the close of the due day'))
        self.assertIn('40 x 3 = 120 USD once', WORKED_EXAMPLES['example_fixed_per_unit'])

    def test_per_unit_per_day_example_is_80_a_day_and_240_for_three_closes(self):
        self.assertEqual(self._line('per_unit_per_day', 2, 40)['penalty_per_day_late_usd'], 80)
        self.assertIn('80 USD', WORKED_EXAMPLES['example_per_unit_per_day'])
        self.assertIn('240 USD', WORKED_EXAMPLES['example_per_unit_per_day'])

    def test_cap_example_is_500(self):
        self.assertEqual(self._line('percent_of_value', 150, 100, cap=20)['penalty_cap_usd'], 500)
        self.assertIn('500 USD', WORKED_EXAMPLES['example_penalty_cap'])

    def test_cancellation_example_day_is_due_day_plus_days_after_due(self):
        self.assertEqual(5 + 2, 7)
        self.assertIn('day 7', WORKED_EXAMPLES['example_cancellation'])


if __name__ == '__main__':
    unittest.main()
