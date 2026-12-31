"""S01 v0.9: property tests (Hypothesis) on the world, runner, replay and the independent checker.

v0.9 runs through the SAME generic suites as the earlier versions (conservation, no negative stock, budget, replay,
the checker agrees and rejects every mutated history). Then the properties of the three changes:

#84 cancelled_by  CancelledBy      #84 days argument  DaysArgument
#85 worked examples  WorkedExamples    #87 rate-card tables  RateCardTables
"""
import json
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
import test_s01_verifier_mutation_property as tm
import test_s01_versions_property as tp
from supplychainworld import dynamic_verifier_v9 as vf9
from supplychainworld.dynamic_verifier_v6 import OUTCOME_WORDS
from support.s01_v9 import V9
from support.s01_versions import fixture_or_generated

Properties_v09 = tp.make_cases(V9)
VerifierMutation_v09 = tm.make_cases(V9)

PRIVATE = ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'hidden', 'answer')
scenarios = fixture_or_generated(V9)


def a_call(data, view):
    """A tool call drawn from what the view shows: reads, releases, purchases, advance with and without days."""
    kind = data.draw(st.sampled_from(['advance', 'days', 'days', 'release', 'commit', 'read']))
    if kind == 'advance':
        return {'tool': 'advance_day', 'arguments': {}}
    if kind == 'days':
        return {'tool': 'advance_day', 'arguments': {'days': data.draw(st.integers(1, 6))}}
    if kind == 'read':
        return {'tool': 'read_recovery_offers', 'arguments': {}}
    if kind == 'release':
        return {'tool': 'release_production', 'arguments': {'quantity': data.draw(st.integers(0, view['rules']['capacity'] + 1))}}
    choice = data.draw(st.sampled_from(['expedite', 'alternate']))
    return {'tool': 'commit_recovery', 'arguments': {'choice': choice, 'quantity': data.draw(st.integers(0, 6))}}


def run_generated(scenario, horizon, data, steps=30):
    runner = V9.runner(scenario, horizon)
    n = {'i': 0}

    def agent(obs):
        n['i'] += 1
        view = runner.view()
        return a_call(data, view) if n['i'] <= steps else {'tool': 'advance_day', 'arguments': {'days': 99}}
    return runner.run(agent), runner


def views_of(transcript):
    return [transcript['initial']['view']] + [a['view_before'] for a in transcript['attempts']]


class CancelledBy(unittest.TestCase):
    """#84: a cancelled order says the world's rule closed it; nothing blames the agent."""

    @given(scenarios, st.data())
    @settings(max_examples=60)
    def test_every_row_says_world_rule_exactly_when_units_were_cancelled(self, sc, data):
        scenario, horizon = sc
        transcript, _ = run_generated(scenario, horizon, data)
        for view in views_of(transcript):
            for row in view['state']['orders']:
                self.assertIn('cancelled_by', row)
                self.assertEqual(row['cancelled_by'], 'world_rule' if row['cancelled'] > 0 else None)
                if row['cancelled'] > 0:
                    self.assertEqual(row['status'], 'cancelled')

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_the_checker_flags_a_row_that_blames_the_agent_or_hides_the_cancellation(self, sc, data):
        scenario, horizon = sc
        transcript, _ = run_generated(scenario, horizon, data)
        hit = [(i, j) for i, a in enumerate(transcript['attempts']) for j, o in enumerate(a['view_before']['state']['orders'])
               if o['cancelled'] > 0 and a['observation']['mode'] == 'full']
        if not hit:
            return
        i, j = hit[0]
        bad = deepcopy(transcript)
        bad['attempts'][i]['observation']['state']['orders'][j]['cancelled_by'] = data.draw(st.sampled_from(['agent', None, 'supplier']))
        codes = {v['code'] for v in vf9.verify_observations(scenario, bad, horizon_days=horizon)}
        self.assertTrue(codes & {'observation_state_mismatch', 'view_before_mismatch'}, codes)


class DaysArgument(unittest.TestCase):
    """#84: `days` closes up to that many days, stops early on its own rule, and is the same as single advances."""

    @given(scenarios, st.integers(1, 12), st.integers(0, 4))
    @settings(max_examples=60)
    def test_days_n_equals_that_many_single_advances_and_stops_by_the_stated_rule(self, sc, n, warmup):
        scenario, horizon = sc
        a, b = V9.runner(scenario, horizon), V9.runner(scenario, horizon)
        for r in (a, b):
            for _ in range(warmup):
                r.attempt({'tool': 'advance_day', 'arguments': {}})
        was = a._world.snapshot()
        seen = (len(was['signals']), len(was['notices']))
        rec = a.attempt({'tool': 'advance_day', 'arguments': {'days': n}})
        if was['phase'] != 'action':
            self.assertFalse(rec['accepted'])                  # an advance after the end is refused, never a no-op
            return
        self.assertTrue(rec['accepted'])
        k = rec['result']['days_advanced']
        self.assertTrue(1 <= k <= n)
        for _ in range(k):
            b.attempt({'tool': 'advance_day', 'arguments': {}})
        self.assertEqual(a._world.snapshot(), b._world.snapshot())
        self.assertEqual(a._world.history(), b._world.history())
        after = a._world.snapshot()
        if k < n:                                       # it stopped early: the episode ended or a new alert item is shown
            self.assertTrue(after['phase'] == 'complete' or (len(after['signals']), len(after['notices'])) != seen)
        else:                                           # it ran all the days asked: no early stop was owed before the last
            self.assertEqual(k, n)

    @given(scenarios, st.data())
    @settings(max_examples=50)
    def test_runs_with_days_replay_and_pass_the_checker(self, sc, data):
        scenario, horizon = sc
        transcript, runner = run_generated(scenario, horizon, data)
        world = runner._world
        report = vf9.verify_run(scenario, world.history(), transcript, horizon_days=horizon,
                                scorecard=world.scorecard() if transcript['status'] == 'complete' else None)
        self.assertEqual(report.violations, [])
        ok, diffs = V9.replay(transcript, V9.factory(scenario, horizon))
        self.assertTrue(ok, diffs)

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_a_wrong_days_advanced_in_the_record_is_flagged(self, sc, data):
        scenario, horizon = sc
        transcript, _ = run_generated(scenario, horizon, data)
        spots = [a for a in transcript['attempts'] if a['tool'] == 'advance_day' and a['accepted'] and 'days' in a['arguments']]
        if not spots:
            return
        bad = deepcopy(transcript)
        target = bad['attempts'][spots[0]['seq'] - 1]
        target['result']['days_advanced'] += data.draw(st.sampled_from([-1, 1, 5]))
        codes = {v['code'] for v in vf9.verify_observations(scenario, bad, horizon_days=horizon)}
        self.assertIn('days_advanced_mismatch', codes)

    @given(scenarios, st.sampled_from([0, -1, -100, 2.0, 2.5, True, False, None, '2', [], {}, 10 ** 30]))
    @settings(max_examples=40)
    def test_a_bad_days_value_is_refused_with_a_stated_reason_and_changes_nothing(self, sc, bad):
        scenario, horizon = sc
        runner = V9.runner(scenario, horizon)
        before = deepcopy(runner._world.snapshot())
        rec = runner.attempt({'tool': 'advance_day', 'arguments': {'days': bad}})
        if bad == 10 ** 30:                                     # a huge whole number is fine: it stops at the end
            self.assertTrue(rec['accepted'])                    # it stops at the end or at the next new alert item
            self.assertGreaterEqual(rec['result']['days_advanced'], 1)
            return
        self.assertFalse(rec['accepted'])
        self.assertEqual(rec['reason'], 'days must be a whole number above zero')
        self.assertEqual(runner._world.snapshot(), before)


class WorkedExamples(unittest.TestCase):
    """#85: the stated rules carry the examples at every step, and the checker notices a missing or altered one."""

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_every_view_carries_every_example_with_no_outcome_wording_or_hidden_name(self, sc, data):
        scenario, horizon = sc
        transcript, _ = run_generated(scenario, horizon, data, steps=12)
        for view in views_of(transcript):
            conventions = view['rules']['conventions']
            self.assertEqual(vf9.check_conventions(conventions), [])
            for key in vf9.REQUIRED_STATEMENTS:
                text = conventions['statements'][key].lower()
                for word in OUTCOME_WORDS + PRIVATE:
                    self.assertNotIn(word, text)

    @given(st.sampled_from(sorted(vf9.REQUIRED_STATEMENTS)), st.sampled_from(['drop', 'alter', 'empty', 'swap']))
    @settings(max_examples=40)
    def test_the_checker_flags_a_missing_or_altered_statement(self, key, how):
        conventions = {'statements': dict(vf9.REQUIRED_STATEMENTS), 'parameters': {}}
        statements = conventions['statements']
        if how == 'drop':
            del statements[key]
        elif how == 'alter':
            statements[key] = statements[key].replace('1', '2', 1) if '1' in statements[key] else statements[key] + ' x'
        elif how == 'empty':
            statements[key] = ''
        else:
            other = next(k for k in statements if k != key)
            statements[key], statements[other] = statements[other], statements[key]
        self.assertTrue(vf9.check_conventions(conventions))

    def test_the_checker_rejects_missing_conventions(self):
        for junk in (None, [], 'x', {}, {'statements': []}, {'statements': None}):
            self.assertTrue(vf9.check_conventions(junk))


class RateCardTables(unittest.TestCase):
    """#87: every cell of both rate cards, the budget left and today's offers are checked against the scenario."""

    def _first_alert_run(self):
        f = next(x for x in V9.fixtures() if x['fixture_id'] == 's09-sudden-5d')
        runner = V9.runner(f['scenario'], f['horizon_days'])
        calls = iter([{'tool': 'read_state', 'arguments': {}}])
        return f, runner.run(lambda o: next(calls, None))

    def test_the_first_view_of_the_sudden_scenario_already_shows_offers(self):
        f, t = self._first_alert_run()
        self.assertIsNotNone(t['attempts'][0]['observation']['rules'].get('recovery_offers'))
        self.assertEqual(vf9.verify_observations(f['scenario'], t, horizon_days=f['horizon_days']), [])

    @given(st.sampled_from(['expedite', 'alternate']), st.integers(0, 3), st.sampled_from(['day', 'premium_pct', 'unit_cost', 'arrival_day']),
           st.sampled_from([-1, 1, 7]), st.sampled_from(['change', 'drop_row', 'swap_rows', 'add_key']))
    @settings(max_examples=80)
    def test_a_wrong_missing_extra_or_reordered_cell_is_a_rate_card_mismatch(self, choice, row, field, delta, how):
        f, t = self._first_alert_run()
        bad = deepcopy(t)
        card = bad['attempts'][0]['observation']['rules']['recovery_offers'][choice]['rate_card']
        row = min(row, len(card) - 1)
        if how == 'change':
            card[row][field] += delta
        elif how == 'drop_row':
            card.pop(row)
        elif how == 'swap_rows':
            if len(card) < 2:
                return
            card[0], card[-1] = card[-1], card[0]
            if card[0] == card[-1]:
                return
        else:
            card[row]['verdict'] = 'cheap'
        codes = {v['code'] for v in vf9.verify_observations(f['scenario'], bad, horizon_days=f['horizon_days'])}
        self.assertIn('rate_card_mismatch', codes)

    @given(st.sampled_from(['expedite', 'alternate']), st.sampled_from(['unit_cost', 'premium_pct', 'arrival_day', 'max_units']),
           st.sampled_from([-1, 1, 9]))
    @settings(max_examples=40)
    def test_a_wrong_offer_for_today_is_a_rate_card_mismatch(self, choice, field, delta):
        f, t = self._first_alert_run()
        bad = deepcopy(t)
        today = bad['attempts'][0]['observation']['rules']['recovery_offers'][choice]['today']
        if today is None:
            return
        today[field] += delta
        codes = {v['code'] for v in vf9.verify_observations(f['scenario'], bad, horizon_days=f['horizon_days'])}
        self.assertIn('rate_card_mismatch', codes)

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_honest_runs_never_trip_the_table_check(self, sc, data):
        scenario, horizon = sc
        transcript, _ = run_generated(scenario, horizon, data, steps=15)
        codes = {v['code'] for v in vf9.verify_observations(scenario, transcript, horizon_days=horizon)}
        self.assertNotIn('rate_card_mismatch', codes)
        self.assertNotIn('conventions_mismatch', codes)


if __name__ == '__main__':
    unittest.main()
