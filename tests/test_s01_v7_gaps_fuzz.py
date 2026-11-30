"""S01 v0.7: three gaps that the mutation probe found in stage 1 (docs/reviews/2026-11-30-mutation-testing-stage1.md).

Each test below fails if the matching one-line bug is planted in the source, and passes on the real code:

* the checker names a wrong-day event as `event_day_mismatch` (not only rejects the run through some other rule);
* the runner refuses a delta that names an unknown section or carries a `changes` that is not an object;
* the per-day attempt limit is exact (n accepted, the n+1th refused) and attempt numbers stay consecutive, also for an
  agent failure.
"""
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import agent_runner_v7 as r7
from support.s01_v7 import V7
from support.s01_versions import fixture_or_generated, scripted_transcript, fixture_scenario

scenarios = fixture_or_generated(V7)
COMMANDS = ('release', 'recovery', 'commit', 'cancel')
JUNK = st.one_of(st.none(), st.booleans(), st.integers(-5, 5), st.text(max_size=5), st.lists(st.integers(), max_size=3))


class CheckerNamesTheDayMismatch(unittest.TestCase):
    @given(scenarios, st.sampled_from(V7.policies), st.randoms(use_true_random=False))
    @settings(max_examples=40)
    def test_an_action_event_moved_to_another_day_is_flagged_as_event_day_mismatch(self, sc, policy, rnd):
        scenario, horizon = sc
        transcript, runner = scripted_transcript(V7, scenario, horizon, policy)
        world = runner._world
        history, card, sd = deepcopy(world.history()), world.scorecard(), V7.scenario_dict(world)
        idx = [i for i, e in enumerate(history) if e.get('kind') in COMMANDS]
        if not idx:
            return
        history[rnd.choice(idx)]['day'] += 1
        verdict = V7.verify(sd, history, horizon, scorecard=card, actions=V7.actions(transcript))
        self.assertIn('event_day_mismatch', {v['code'] for v in verdict.violations})


class DeltaSections(unittest.TestCase):
    def _first_two(self):
        scenario, horizon = fixture_scenario(V7, V7.fixtures()[0])
        transcript, _ = scripted_transcript(V7, scenario, horizon, 'combo_on_alert')
        obs = [a['observation'] for a in transcript['attempts']]
        return r7.apply_observation(None, obs[0]), deepcopy(obs[1])

    @given(st.text(min_size=1, max_size=8))
    @settings(max_examples=60)
    def test_a_change_naming_an_unknown_section_is_refused(self, name):
        previous, delta = self._first_two()
        if name in r7.CHANGING_SECTIONS:
            return
        delta['changes'][name] = {}
        with self.assertRaises(ValueError):
            r7.apply_observation(previous, delta)

    @given(JUNK)
    @settings(max_examples=40)
    def test_changes_that_is_not_an_object_is_refused(self, junk):
        previous, delta = self._first_two()
        if isinstance(junk, dict):
            return
        delta['changes'] = junk
        with self.assertRaises(ValueError):
            r7.apply_observation(previous, delta)


class AttemptLimitAndNumbering(unittest.TestCase):
    @given(scenarios, st.integers(1, 6))
    @settings(max_examples=30)
    def test_the_per_day_limit_is_exact_and_attempts_are_numbered_without_gaps(self, sc, limit):
        scenario, horizon = sc
        runner = r7.ObservableRunnerV7(V7.world(scenario, horizon), max_attempts_per_day=limit)
        tracker, n = r7.ViewTracker(), {'n': 0}

        def agent(observation):
            tracker.update(observation)
            n['n'] += 1
            if n['n'] > limit + 2:
                return None
            return {'tool': 'read_state', 'arguments': {}}
        t = runner.run(agent)
        day1 = [a for a in t['attempts'] if a['day'] == 1]
        self.assertEqual([a['accepted'] for a in day1], [True] * limit + [False, False])
        self.assertEqual({a['category'] for a in day1 if not a['accepted']}, {'attempt_limit'})
        self.assertEqual([a['seq'] for a in t['attempts']], list(range(1, len(t['attempts']) + 1)))

    @given(scenarios, st.integers(0, 4))
    @settings(max_examples=20)
    def test_an_agent_failure_is_recorded_with_the_next_attempt_number(self, sc, reads):
        scenario, horizon = sc
        runner = r7.ObservableRunnerV7(V7.world(scenario, horizon))
        calls = {'n': 0}

        def agent(observation):
            calls['n'] += 1
            if calls['n'] > reads:
                raise RuntimeError('boom')
            return {'tool': 'read_state', 'arguments': {}}
        t = runner.run(agent)
        self.assertEqual(t['status'], 'agent_error')
        self.assertEqual([a['seq'] for a in t['attempts']], list(range(1, reads + 2)))
        self.assertEqual(t['attempts'][-1]['category'], 'agent_error')


if __name__ == '__main__':
    unittest.main()
