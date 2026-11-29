"""S01 v0.7 change 2: a quantity that is not above zero is refused by the world itself.

Properties (Hypothesis) and fuzz tests, plus pinned examples. The world refuses, the refusal is a recorded event (so it
replays), the independent checker accepts the honest record of it and rejects a record that accepted it or that carries
the wrong reason. Nothing here calls a model.

Traceability: change 2 -> QuantityProperties, QuantityFuzz, PinnedExamples (see docs/acceptance/s01-v07-traceability.md).
"""
import json
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import dynamic_verifier_v7 as vf7
from supplychainworld.agent_runner_v7 import rule_for_reason_v7
from support.regression import load_regressions, record_on_failure
from support.s01_v7 import V7
from support.s01_versions import fixture_or_generated, informed_call

NOT_POSITIVE = 'quantity must be above zero'
NOT_WHOLE = 'quantity must be a positive integer'
scenarios = fixture_or_generated(V7)
NON_POSITIVE = st.one_of(st.just(0), st.just(-1), st.integers(-10 ** 18, 0))


def poison_calls(quantity):
    return [{'tool': 'release_production', 'arguments': {'quantity': quantity}},
            {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite', 'quantity': quantity}},
            {'tool': 'commit_recovery', 'arguments': {'choice': 'alternate', 'quantity': quantity}}]


class QuantityProperties(unittest.TestCase):
    @given(scenarios, st.data(), NON_POSITIVE)
    @settings(max_examples=80)
    def test_a_zero_or_negative_quantity_is_always_refused_with_the_stated_reason_and_changes_nothing(self, sc, data, quantity):
        scenario, horizon = sc
        runner = V7.runner(scenario, horizon)
        world = runner._world
        for _ in range(data.draw(st.integers(0, 25))):
            if world.snapshot()['phase'] == 'complete':
                break
            runner.attempt(informed_call(V7, runner.view(), data))
            for call in poison_calls(quantity):
                before, history_before = world.snapshot(), len(world.history())
                rec = runner.attempt(deepcopy(call))
                self.assertFalse(rec['accepted'], call)
                if rec['category'] == 'attempt_limit':                            # refused by the runner, before the world
                    continue
                self.assertEqual(world.snapshot(), before, 'a refused quantity changed the state')
                self.assertEqual(rec['state_changes'], {})
                self.assertIsNotNone(rule_for_reason_v7(rec['reason']), rec['reason'])
                new = world.history()[history_before:]
                self.assertEqual(len(new), 1)                                     # exactly one recorded, rejected event
                self.assertFalse(new[0]['accepted'])
                self.assertEqual(new[0]['reason'], rec['reason'])
                if call['tool'] == 'release_production' and before['phase'] == 'action' and before['scheduled_production'] is None:
                    self.assertEqual(rec['reason'], NOT_POSITIVE)

    @given(scenarios, st.data(), NON_POSITIVE)
    @settings(max_examples=60)
    def test_the_honest_record_of_a_refusal_passes_the_checker_and_replays(self, sc, data, quantity):
        scenario, horizon = sc
        runner = V7.runner(scenario, horizon)
        world = runner._world
        count = {'n': 0}

        def agent(view):
            count['n'] += 1
            if count['n'] > 40:
                return {'tool': 'advance_day', 'arguments': {}}
            call = informed_call(V7, view, data) if count['n'] <= 20 else {'tool': 'advance_day', 'arguments': {}}
            if data.draw(st.booleans()):
                call = data.draw(st.sampled_from(poison_calls(quantity)))
            return call
        transcript = runner.run(agent)
        sd = V7.scenario_dict(world)
        report = V7.verify(sd, world.history(), horizon)
        self.assertEqual(report.violations, [])
        ok, diffs = V7.replay(transcript, V7.factory(scenario, horizon))
        self.assertTrue(ok, diffs)

    @given(scenarios, st.data(), NON_POSITIVE, st.sampled_from(['release', 'expedite', 'alternate']))
    @settings(max_examples=80)
    def test_a_record_that_accepted_a_non_positive_quantity_is_rejected_by_the_checker(self, sc, data, quantity, kind):
        scenario, horizon = sc
        runner = V7.runner(scenario, horizon)
        world = runner._world
        # run until a refusal of the wanted kind can legally be attempted (an alert for recoveries)
        for _ in range(12):
            view = runner.view()
            alert = bool(view['state']['signals'] or view['state']['notices'])
            if kind == 'release' or alert:
                break
            runner.attempt({'tool': 'advance_day', 'arguments': {}})
        call = poison_calls(quantity)[{'release': 0, 'expedite': 1, 'alternate': 2}[kind]]
        if world.snapshot()['phase'] == 'complete':
            return
        runner.attempt(call)
        history = deepcopy(world.history())
        sd = V7.scenario_dict(world)
        i = max(k for k, e in enumerate(history) if e['kind'] in ('release', 'recovery') and not e['accepted'])
        if history[i]['reason'] not in (NOT_POSITIVE, NOT_WHOLE) or history[i]['day'] != world.snapshot()['day']:
            return                                                              # refused for an earlier rule (e.g. no alert)
        self.assertEqual(V7.verify(sd, history, horizon).violations, [])
        forged = deepcopy(history)
        forged[i]['accepted'], forged[i]['reason'] = True, None
        self.assertIn('invalid_quantity', V7.verify(sd, forged, horizon).codes())
        wrong = deepcopy(history)
        wrong[i]['reason'] = 'quantity must be a positive integer' if history[i]['reason'] == NOT_POSITIVE else NOT_POSITIVE
        self.assertIn('refusal_reason_mismatch', V7.verify(sd, wrong, horizon).codes())
        blank = deepcopy(history)
        blank[i]['reason'] = None
        self.assertIn('refusal_reason_mismatch', V7.verify(sd, blank, horizon).codes())

    @given(scenarios, st.data())
    @settings(max_examples=60)
    def test_a_positive_quantity_is_still_judged_by_the_older_rules_only(self, sc, data):
        """Valid play is unchanged: any call with a positive whole quantity is refused only for an older rule."""
        scenario, horizon = sc
        runner = V7.runner(scenario, horizon)
        world = runner._world
        for _ in range(25):
            if world.snapshot()['phase'] == 'complete':
                break
            call = informed_call(V7, runner.view(), data)
            q = call['arguments'].get('quantity')
            rec = runner.attempt(call)
            if not rec['accepted'] and type(q) is int and q >= 1:
                self.assertNotIn(rec['reason'], (NOT_POSITIVE, NOT_WHOLE))

    def test_saved_regressions_still_pass(self):
        for example in load_regressions('v07_quantity'):
            with record_on_failure('v07_quantity', example):
                runner = V7.runner(example['scenario'], example['horizon'])
                rec = runner.attempt(example['call'])
                self.assertFalse(rec['accepted'])
                self.assertEqual(rec['reason'], example['reason'])


class QuantityFuzz(unittest.TestCase):
    JUNK = st.one_of(st.none(), st.booleans(), st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=8),
                     st.integers(-10 ** 30, 10 ** 30), st.lists(st.integers(), max_size=3),
                     st.dictionaries(st.text(max_size=4), st.integers(), max_size=2))

    @given(scenarios, JUNK, st.integers(0, 3))
    @settings(max_examples=200)
    def test_any_junk_quantity_through_the_tool_interface_never_crashes_never_changes_state_and_is_refused_unless_valid(self, sc, junk, advance):
        scenario, horizon = sc
        runner = V7.runner(scenario, horizon)
        world = runner._world
        for _ in range(advance):
            runner.attempt({'tool': 'advance_day', 'arguments': {}})
        for call in poison_calls(junk):
            before = world.snapshot()
            try:
                rec = runner.attempt(call)
            except Exception as exc:                                              # noqa: BLE001
                self.fail(f'crash on {call!r}: {exc!r}')
            if rec['accepted']:
                self.assertTrue(type(junk) is int and junk >= 1, f'accepted {junk!r}')
                continue
            self.assertEqual(world.snapshot(), before)
            json.dumps(rec)                                                       # the record stays JSON-safe
            self.assertFalse(any(m in str(rec['reason']).lower() for m in ('delay_outcome', 'delayed_arrival_day', 'hidden')))
            if junk is not None and type(junk) is int and junk < 1 and rec['category'] != 'attempt_limit':
                self.assertIn(rec['reason'], (NOT_POSITIVE, 'recovery unavailable: no disruption alert yet',
                                              'daily production already released', 'episode is closed'))

    @given(JUNK)
    @settings(max_examples=100)
    def test_the_checker_never_crashes_on_a_junk_quantity_in_a_recorded_refusal(self, junk):
        fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-sudden-5d')
        runner = V7.runner(fixture['scenario'], fixture['horizon_days'])
        runner.attempt({'tool': 'release_production', 'arguments': {'quantity': 0}})
        history = deepcopy(runner._world.history())
        i = max(k for k, e in enumerate(history) if e['kind'] == 'release')
        history[i]['details']['quantity'] = junk
        report = V7.verify(fixture['scenario'], history, fixture['horizon_days'])      # must not raise
        if type(junk) is not int:
            self.assertFalse(report.feasible)


class PinnedExamples(unittest.TestCase):
    def setUp(self):
        fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-sudden-5d')
        self.runner = V7.runner(fixture['scenario'], fixture['horizon_days'])
        self.world = self.runner._world

    def test_a_release_of_zero_is_refused_with_the_clear_reason_and_recorded(self):
        before = self.world.snapshot()
        rec = self.runner.attempt({'tool': 'release_production', 'arguments': {'quantity': 0}})
        self.assertEqual((rec['accepted'], rec['reason'], rec['category']), (False, 'quantity must be above zero', 'invalid_action'))
        self.assertEqual(self.world.snapshot(), before)
        last = self.world.history()[-1]
        self.assertEqual((last['kind'], last['accepted'], last['reason'], last['details']), ('release', False, NOT_POSITIVE, {'quantity': 0}))
        self.assertIsNone(self.world.snapshot()['scheduled_production'])

    def test_a_refused_zero_does_not_use_up_the_daily_release(self):
        self.runner.attempt({'tool': 'release_production', 'arguments': {'quantity': 0}})
        self.assertTrue(self.runner.attempt({'tool': 'release_production', 'arguments': {'quantity': 4}})['accepted'])

    def test_a_negative_and_a_zero_recovery_are_refused_the_same_way(self):
        for q in (0, -3):
            rec = self.runner.attempt({'tool': 'commit_recovery', 'arguments': {'choice': 'alternate', 'quantity': q}})
            self.assertEqual((rec['accepted'], rec['reason']), (False, NOT_POSITIVE))
        self.assertEqual(self.world.snapshot()['commitments'], [])

    def test_non_whole_quantities_keep_the_older_reason(self):
        for q in (1.0, '3', True, None, [1]):
            rec = self.runner.attempt({'tool': 'release_production', 'arguments': {'quantity': q}})
            self.assertEqual(rec['reason'], NOT_WHOLE, q)

    def test_the_reason_is_a_stated_rule_that_tells_the_agent_what_to_do(self):
        from supplychainworld.agent_runner_v7 import RULES_V7
        self.assertEqual(rule_for_reason_v7(NOT_POSITIVE), 'whole_units')
        self.assertIn('above zero', RULES_V7['whole_units'])
        self.assertIn('advance the day', RULES_V7['whole_units'])

    def test_the_v06_world_accepted_zero_and_the_v07_checker_would_not_pass_that_record(self):
        from supplychainworld.dynamic_v6 import OperationalWorldV6, ScenarioV6
        fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-sudden-5d')
        old = OperationalWorldV6(fixture['horizon_days'], scenario=ScenarioV6(**fixture['scenario']))
        self.assertTrue(old.release_production(0)['accepted'])
        history = deepcopy(old.history())
        for e in history:
            e['state']['schema_version'] = e['state']['runtime_version'] = '7.0'
        self.assertIn('invalid_quantity', V7.verify(fixture['scenario'], history, fixture['horizon_days']).codes())

    def test_the_checker_gives_the_expected_reason_text(self):
        self.assertEqual(vf7.expected_quantity_reason(0), NOT_POSITIVE)
        self.assertEqual(vf7.expected_quantity_reason(-5), NOT_POSITIVE)
        self.assertEqual(vf7.expected_quantity_reason(2.5), NOT_WHOLE)
        self.assertEqual(vf7.expected_quantity_reason(True), NOT_WHOLE)


if __name__ == '__main__':
    unittest.main()
