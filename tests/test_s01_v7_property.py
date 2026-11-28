"""S01 v0.7: property tests (Hypothesis) on the simulator, runner, replay and the independent checker.

v0.7 is run through the SAME generic property suites the earlier versions use (`make_cases` from
test_s01_versions_property and test_s01_verifier_mutation_property: conservation, no negative stock, budget, one release
a day, rejected commands change nothing, time moves forward, penalties and cancellations follow the written contract,
replay reproduces the run, the checker agrees and rejects every mutated history). Then the properties specific to v0.7.
Each class says which of Kish's three changes it proves:

change 1 (lateness-cost line)   LatenessLine
change 2 (non-positive quantity) NonPositiveQuantities
change 3 (changes-only views)   ChangesOnlyObservations (in test_s01_v7_observations_property.py)
"""
import unittest

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
import test_s01_verifier_mutation_property as tm
import test_s01_versions_property as tp
from supplychainworld import dynamic_v7 as d7
from supplychainworld import dynamic_verifier_v7 as vf7
from supplychainworld.dynamic_verifier_v6 import OUTCOME_WORDS
from support.regression import load_regressions, record_on_failure
from support.s01_v7 import V7, SCENARIOS_V7
from support.s01_versions import drive, fixture_or_generated

Properties_v07 = tp.make_cases(V7)
VerifierMutation_v07 = tm.make_cases(V7)


def penalty_rule(terms, order_row):
    """The written penalty rule, evaluated by the test itself on the visible quantities (a third implementation)."""
    left = order_row['quantity'] - order_row['delivered'] - order_row['cancelled']
    if terms['penalty_type'] == 'percent_of_value':
        per_day = (left * terms['unit_value'] * terms['penalty_rate']) // 10000
    else:                                     # fixed_per_unit and per_unit_per_day both quote rate x undelivered units
        per_day = left * terms['penalty_rate']
    cap = None
    if terms['penalty_cap_pct'] is not None:
        cap = (order_row['quantity'] * terms['unit_value'] * terms['penalty_cap_pct']) // 100
    return left, per_day, cap


def twin_of(scenario):
    """The same visible parameters with the opposite hidden outcome."""
    if scenario['delay_outcome'] == 'delay':
        return dict(scenario, delay_outcome='none', delayed_arrival_day=None)
    return dict(scenario, delay_outcome='delay', delayed_arrival_day=scenario['primary_promised_day'] + 2)


class LatenessLine(unittest.TestCase):
    """Change 1. The line is the penalty rule on visible quantities, appears with the alert, and says nothing else."""
    scenarios = fixture_or_generated(V7)

    def _check_view(self, scenario, view):
        state, line = view['state'], view['lateness_cost']
        alert = bool(state['signals'] or state['notices'])
        if not alert:
            self.assertIsNone(line)
            return
        terms = {o['order_id']: o for o in view['rules']['orders']}
        open_rows = [o for o in state['orders'] if o['status'] == 'open']
        self.assertEqual([r['order_id'] for r in line['orders']], [o['order_id'] for o in open_rows])
        for row, o in zip(line['orders'], open_rows):
            left, per_day, cap = penalty_rule(terms[o['order_id']], o)
            self.assertEqual((row['undelivered_units'], row['penalty_per_day_late_usd'], row['penalty_cap_usd']), (left, per_day, cap))
            self.assertEqual(set(row), {'order_id', 'undelivered_units', 'penalty_per_day_late_usd', 'charged', 'penalty_cap_usd'})
        self.assertEqual(vf7.check_lateness_lines(scenario, [view]), [])

    @given(scenarios, st.data())
    @settings(max_examples=60)
    def test_the_line_equals_the_penalty_rule_on_visible_quantities_at_every_step(self, sc, data):
        scenario, horizon = sc
        transcript, runner = drive(V7, scenario, horizon, data, steps=30)
        views = [transcript['initial']['view']] + [a['view_before'] for a in transcript['attempts']]
        for view in views:
            self._check_view(scenario, view)

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_the_line_never_changes_with_the_hidden_delay_before_the_firm_notice(self, sc, data):
        scenario, horizon = sc
        calls = data.draw(st.lists(st.sampled_from([
            {'tool': 'advance_day', 'arguments': {}}, {'tool': 'release_production', 'arguments': {'quantity': 1}},
            {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite', 'quantity': 1}},
            {'tool': 'commit_recovery', 'arguments': {'choice': 'alternate', 'quantity': 1}}]), max_size=25))
        runs = []
        for s in (scenario, twin_of(scenario)):
            try:
                runner = V7.runner(s, horizon)
            except ValueError:
                return                                              # the twin is not a valid scenario
            views = [runner.view()]
            for call in calls:
                runner.attempt(call)
                views.append(runner.view())
            runs.append(views)
        for a, b in zip(*runs):
            if a['state']['notices'] or b['state']['notices']:
                break
            self.assertEqual(a, b, 'a view differed between hidden-outcome twins before the firm notice')
            self.assertEqual(a['lateness_cost'], b['lateness_cost'])

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_the_line_carries_no_outcome_wording_and_no_hidden_parameter(self, sc, data):
        scenario, horizon = sc
        transcript, runner = drive(V7, scenario, horizon, data, steps=30)
        for a in transcript['attempts']:
            line = a['view_before']['lateness_cost']
            if line is None:
                continue
            text = repr(line).lower()
            for word in OUTCOME_WORDS + ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'hidden', 'answer'):
                self.assertNotIn(word, text)
            self.assertEqual(set(line), {'basis', 'orders'})

    @given(scenarios)
    @settings(max_examples=40)
    def test_the_line_function_depends_only_on_the_visible_terms_and_rows(self, sc):
        scenario, horizon = sc
        runner = V7.runner(scenario, horizon)
        view = runner.view()
        again = d7.lateness_line(view['rules']['orders'], view['state']['orders'])
        self.assertEqual(again, d7.lateness_line(view['rules']['orders'], view['state']['orders']))
        # a tampered visible row changes the line exactly as the rule says; nothing else is read
        rows = [dict(r, delivered=min(r['quantity'], r['delivered'] + 1)) for r in view['state']['orders']]
        for row, o in zip(d7.lateness_line(view['rules']['orders'], rows)['orders'], rows):
            terms = next(t for t in view['rules']['orders'] if t['order_id'] == o['order_id'])
            self.assertEqual(row['penalty_per_day_late_usd'], penalty_rule(terms, o)[1])

    def test_the_checker_flags_a_wrong_missing_or_early_line(self):
        fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-sudden-5d')
        scenario = dict(fixture['scenario'], notice_day=2, primary_promised_day=3, delayed_arrival_day=5)   # no alert on day 1
        scenario['scenario_id'] = d7.opaque_label(scenario)
        horizon = fixture['horizon_days']
        runner = V7.runner(scenario, horizon)
        runner.attempt({'tool': 'advance_day', 'arguments': {}})     # day 2: the firm notice is visible
        good = runner.view()
        self.assertEqual(vf7.check_lateness_lines(scenario, [good]), [])
        wrong = {**good, 'lateness_cost': {**good['lateness_cost'], 'orders': [dict(good['lateness_cost']['orders'][0],
                                                                                    penalty_per_day_late_usd=1)]}}
        self.assertTrue(vf7.check_lateness_lines(scenario, [wrong]))
        self.assertTrue(vf7.check_lateness_lines(scenario, [{**good, 'lateness_cost': None}]))
        early = V7.runner(scenario, horizon).view()
        self.assertEqual(vf7.check_lateness_lines(scenario, [early]), [])
        self.assertTrue(vf7.check_lateness_lines(scenario, [{**early, 'lateness_cost': good['lateness_cost']}]))
        wordy = {**good, 'lateness_cost': {**good['lateness_cost'], 'basis': 'the order will be delayed'}}
        self.assertTrue(vf7.check_lateness_lines(scenario, [wordy]))

    def test_saved_regressions_still_pass(self):
        for example in load_regressions('v07_lateness'):
            with record_on_failure('v07_lateness', example):
                runner = V7.runner(example['scenario'], example['horizon'])
                self._check_view(example['scenario'], runner.view())


if __name__ == '__main__':
    unittest.main()
