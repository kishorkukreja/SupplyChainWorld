"""S01 v0.9: every refusal the world or runner can give has a stated rule, and the stated rules carry worked examples.

#85: one worked example per penalty type (plus cap and cancellation) is in the rules the agent sees; the refusal texts
for budget, window, units and the demand cap are triggered by scripted bad actions (not by a model run) and each maps to a
stated rule. Practitioner values stay PROVISIONAL.
"""
import ast
import json
import unittest
from copy import deepcopy
from pathlib import Path

import support  # noqa: F401
from supplychainworld.agent_runner_v9 import (CONVENTION_RULE_IDS_V9, REJECTION_RULES_V9, RULES_V9, TOOL_RULES_V9,
                                              ObservableRunnerV9, rule_for_reason_v9)
from supplychainworld.dynamic_v9 import (CONVENTION_PARAMETERS_V9, CONVENTION_STATEMENTS_V9, OperationalWorldV9,
                                         ScenarioV9, WORKED_EXAMPLES, opaque_label)
from supplychainworld.dynamic_verifier_v6 import OUTCOME_WORDS
from support.s01_v9 import V9
from test_eval19_v2 import literal_text, reasons_in
from test_s01_v7_rules import named_reasons_in

SRC = Path(__file__).resolve().parents[1] / 'src' / 'supplychainworld'
ENFORCING = ('dynamic_v3.py', 'dynamic_v4.py', 'dynamic_v5.py', 'dynamic_v6.py', 'dynamic_v7.py', 'dynamic_v9.py',
             'agent_runner_v3.py', 'agent_runner_v4.py', 'agent_runner_v5.py', 'agent_runner_v6.py', 'agent_runner_v7.py',
             'agent_runner_v9.py')
FIXTURES = {f['fixture_id']: f for f in V9.fixtures()}


def all_reasons():
    found = {}
    for name in ENFORCING:
        source = (SRC / name).read_text()
        for r in reasons_in(source) + named_reasons_in(source):
            found.setdefault(r, []).append(name)
    return found


def runner_for(scenario, horizon):
    return ObservableRunnerV9(OperationalWorldV9(horizon, scenario=ScenarioV9(**scenario)))


class StatedRules(unittest.TestCase):
    def test_the_scan_finds_the_new_reason_in_the_v09_runner(self):
        self.assertIn('agent_runner_v9.py', all_reasons().get('days must be a whole number above zero', []))

    def test_every_enforced_reason_maps_to_a_rule_in_the_v09_table(self):
        for reason in all_reasons():
            rule = rule_for_reason_v9(reason)
            self.assertIsNotNone(rule, f'{reason!r} has no stated rule in agent_runner_v9.REJECTION_RULES_V9')
            self.assertIn(rule, RULES_V9)

    def test_the_days_reason_names_the_rule_that_says_what_to_do(self):
        self.assertEqual(rule_for_reason_v9('days must be a whole number above zero'), 'advance_days')
        self.assertIn('advance_days', TOOL_RULES_V9['advance_day'])
        for word in ('optional days', 'whole number above zero', 'default 1', 'days_advanced', 'stops early'):
            self.assertIn(word, RULES_V9['advance_days'])

    def test_a_new_unmapped_rejection_would_be_caught(self):
        self.assertIsNone(rule_for_reason_v9('a brand new rule nobody stated'))

    def test_the_v09_table_keeps_every_earlier_mapping(self):
        from supplychainworld.agent_runner_v7 import REJECTION_RULES_V7
        for pair in REJECTION_RULES_V7:
            self.assertIn(pair, REJECTION_RULES_V9)

    def test_the_tool_definitions_carry_the_sentences_for_the_rules_they_name_and_the_days_argument(self):
        f = FIXTURES['s09-sudden-5d']
        defs = runner_for(f['scenario'], f['horizon_days']).tool_definitions()
        self.assertEqual({d['name'] for d in defs}, set(TOOL_RULES_V9))
        for d in defs:
            self.assertEqual(d['rules'], list(TOOL_RULES_V9[d['name']]))
            for r in d['rules']:
                self.assertIn(r, RULES_V9)
        advance = next(d for d in defs if d['name'] == 'advance_day')
        self.assertEqual(advance['optional_arguments'], ['action_id', 'days'])

    def test_the_stated_rules_and_conventions_never_name_an_outcome_class_or_a_private_marker(self):
        blob = (json.dumps(RULES_V9) + json.dumps(CONVENTION_STATEMENTS_V9)).lower()
        for word in OUTCOME_WORDS + ('delay_outcome', 'delayed_arrival_day', 'answer key', 'oracle'):
            self.assertNotIn(word, blob)

    def test_every_convention_sentence_is_a_rule_and_is_in_the_block_the_agent_sees(self):
        f = FIXTURES['s09-sudden-5d']
        block = runner_for(f['scenario'], f['horizon_days']).view()['rules']['conventions']
        self.assertEqual(block['statements'], CONVENTION_STATEMENTS_V9)
        self.assertEqual(block['parameters'], CONVENTION_PARAMETERS_V9)
        for key, sentence in CONVENTION_STATEMENTS_V9.items():
            self.assertEqual(RULES_V9['convention_' + key], sentence)
            self.assertIn('convention_' + key, CONVENTION_RULE_IDS_V9)


class WorkedExamplesAreStated(unittest.TestCase):
    def test_there_is_one_example_for_each_penalty_type_the_cap_and_the_cancellation(self):
        for key, penalty_type in (('example_percent_of_value', 'percent_of_value'), ('example_fixed_per_unit', 'fixed_per_unit'),
                                  ('example_per_unit_per_day', 'per_unit_per_day')):
            self.assertIn(penalty_type, WORKED_EXAMPLES[key])
        self.assertIn('penalty_cap_pct', WORKED_EXAMPLES['example_penalty_cap'])
        self.assertIn('cancel_after', WORKED_EXAMPLES['example_cancellation'])

    def test_every_penalty_type_in_the_fixtures_has_an_example(self):
        used = {o['penalty_type'] for f in FIXTURES.values() for o in f['scenario']['orders']}
        self.assertEqual(used - {t for t in ('percent_of_value', 'fixed_per_unit', 'per_unit_per_day')
                                 if 'example_' + t in WORKED_EXAMPLES}, set())

    def test_every_example_says_its_numbers_are_made_up(self):
        for key, text in WORKED_EXAMPLES.items():
            if key.startswith('example_'):
                self.assertIn('made-up numbers, not an order in this plant', text)


class RefusalTextsAreTriggeredByScriptedBadActions(unittest.TestCase):
    """#85 / finding G7: the budget, window, units and demand-cap refusals, triggered on purpose, each with a stated rule."""

    def _refusal(self, runner, call):
        rec = runner.attempt(call)
        self.assertFalse(rec['accepted'], call)
        rule = rule_for_reason_v9(rec['reason'])
        self.assertIsNotNone(rule, rec['reason'])
        self.assertIn(rule, RULES_V9)
        return rec['reason'], rule

    def test_window_units_and_demand_cap(self):
        late = deepcopy(FIXTURES['s09-warned-delayed-10d']['scenario'])
        late['signal_day'], late['notice_day'], late['primary_promised_day'], late['delayed_arrival_day'] = 2, 3, 5, 8   # no alert on day 1
        late['scenario_id'] = opaque_label(late)
        runner = runner_for(late, 10)
        reason, rule = self._refusal(runner, {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite', 'quantity': 1}})
        self.assertEqual(rule, 'alert_first')                                  # before any alert
        runner = runner_for(FIXTURES['s09-sudden-5d']['scenario'], 5)
        today = runner.view()['rules']['recovery_offers']['expedite']['today']
        reason, rule = self._refusal(runner, {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite',
                                                                                 'quantity': today['max_units'] + 1}})
        self.assertEqual(rule, 'offer_units')
        reason, rule = self._refusal(runner, {'tool': 'release_production', 'arguments': {'quantity': 10 ** 6}})
        self.assertIn(rule, ('capacity_material', 'demand_cap'))
        for _ in range(5):                                                       # the window closes
            runner.attempt({'tool': 'advance_day', 'arguments': {}})
        self.assertEqual(runner.view()['state']['phase'], 'complete')

    def test_the_offer_window_refusal(self):
        f = FIXTURES['s09-warned-delayed-10d']
        runner = runner_for(f['scenario'], f['horizon_days'])
        for _ in range(f['horizon_days'] - 1):
            offers = runner.view()['rules'].get('recovery_offers')
            if offers and offers['expedite']['today'] is None:
                _, rule = self._refusal(runner, {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite', 'quantity': 1}})
                self.assertEqual(rule, 'offer_window')
                return
            runner.attempt({'tool': 'advance_day', 'arguments': {}})
        self.fail('no day with a closed expedite window was found')

    def test_the_budget_refusal(self):
        f = deepcopy(FIXTURES['s09-sudden-5d'])
        sc = f['scenario']
        sc['recovery_budget'] = 1
        sc['scenario_id'] = opaque_label(sc)
        runner = runner_for(sc, f['horizon_days'])
        offers = runner.view()['rules']['recovery_offers']
        pick = next((c, o['today']) for c, o in offers.items() if c in ('expedite', 'alternate') and o['today'] and o['today']['unit_cost'] > 1)
        _, rule = self._refusal(runner, {'tool': 'commit_recovery', 'arguments': {'choice': pick[0], 'quantity': 1}})
        self.assertEqual(rule, 'budget')

    def test_the_demand_cap_refusal(self):
        for f in FIXTURES.values():
            runner = runner_for(f['scenario'], f['horizon_days'])
            for _ in range(f['horizon_days']):
                for q in range(1, runner.view()['rules']['capacity'] + 1):
                    if runner.view()['state']['component_on_hand'] < q:
                        break
                    probe = runner_for(f['scenario'], f['horizon_days'])
                    probe._world._s.update(deepcopy(runner._world._s))
                    rec = probe.attempt({'tool': 'release_production', 'arguments': {'quantity': q}})
                    if not rec['accepted'] and 'demand' in rec['reason']:
                        _, rule = self._refusal(runner, {'tool': 'release_production', 'arguments': {'quantity': q}})
                        self.assertEqual(rule, 'demand_cap')
                        return
                runner.attempt({'tool': 'release_production', 'arguments': {'quantity': 1}})
                runner.attempt({'tool': 'advance_day', 'arguments': {}})
        self.fail('no fixture day allowed a release above open demand within capacity and material')


if __name__ == '__main__':
    unittest.main()
