"""S01 v0.7: fuzz tests. Malformed, extreme, duplicated and adversarial input must be refused cleanly, change nothing,
never crash and never leak hidden state.

change 1 (lateness line)       LatenessLineFuzz
change 2 (non-positive qty)    QuantityFuzz (test_s01_v7_quantity_property.py)
change 3 (changes-only views)  ObservationFuzz (test_s01_v7_observations_property.py)
"""
import json
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import dynamic_verifier_v7 as vf7
from support.s01_v7 import V7

JUNK = st.recursive(st.none() | st.booleans() | st.integers(-10 ** 9, 10 ** 9) | st.floats(allow_nan=True) | st.text(max_size=12),
                    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4),
                    max_leaves=12)


def _alert_view():
    fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-multitier-cancel-10d')
    runner = V7.runner(fixture['scenario'], fixture['horizon_days'])
    return fixture['scenario'], runner.view()


class LatenessLineFuzz(unittest.TestCase):
    @given(JUNK)
    @settings(max_examples=200)
    def test_arbitrary_junk_in_place_of_the_line_is_reported_never_crashes_and_is_never_clean(self, junk):
        scenario, view = _alert_view()
        problems = vf7.check_lateness_lines(scenario, [dict(view, lateness_cost=junk)])
        self.assertTrue(problems)

    @given(JUNK)
    @settings(max_examples=200)
    def test_arbitrary_junk_in_place_of_a_whole_view_never_crashes_and_is_never_clean(self, junk):
        scenario, _ = _alert_view()
        problems = vf7.check_lateness_lines(scenario, [junk])
        self.assertTrue(problems)

    @given(st.data())
    @settings(max_examples=150)
    def test_every_single_field_mutation_of_a_good_line_is_caught(self, data):
        scenario, view = _alert_view()
        line = deepcopy(view['lateness_cost'])
        row = data.draw(st.sampled_from(line['orders']))
        key = data.draw(st.sampled_from(['undelivered_units', 'penalty_per_day_late_usd', 'penalty_cap_usd', 'charged', 'order_id']))
        new = data.draw(JUNK)
        if new == row[key] and type(new) is type(row[key]):
            return
        row[key] = new
        self.assertTrue(vf7.check_lateness_lines(scenario, [dict(view, lateness_cost=line)]))

    @given(st.sampled_from(['drop_row', 'duplicate_row', 'extra_key', 'extra_row_key', 'swap_rows', 'outcome_word', 'none']))
    @settings(max_examples=50)
    def test_structural_damage_to_the_line_is_caught(self, how):
        scenario, view = _alert_view()
        line = deepcopy(view['lateness_cost'])
        if how == 'drop_row':
            line['orders'].pop()
        elif how == 'duplicate_row':
            line['orders'].append(deepcopy(line['orders'][0]))
        elif how == 'extra_key':
            line['verdict'] = 'will be late'
        elif how == 'extra_row_key':
            line['orders'][0]['expected_days_late'] = 2
        elif how == 'swap_rows':
            line['orders'].reverse()
        elif how == 'outcome_word':
            line['basis'] += ' The order will be delayed.'
        else:
            line = None
        self.assertTrue(vf7.check_lateness_lines(scenario, [dict(view, lateness_cost=line)]))

    def test_the_good_line_is_clean_and_json_safe(self):
        scenario, view = _alert_view()
        self.assertEqual(vf7.check_lateness_lines(scenario, [view]), [])
        self.assertEqual(json.loads(json.dumps(view['lateness_cost'])), view['lateness_cost'])


if __name__ == '__main__':
    unittest.main()
