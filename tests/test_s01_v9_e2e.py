"""S01 v0.9: end-to-end tests through the entry points a real agent or script uses.

Nothing is mocked (S01 has no network). The model edge is a function that talks to the runner only through JSON text,
the way a real tool-calling agent does. Covered: all 25 scripted episodes through runner, checker, replay and leak scan; an
agent that passes quiet days with `days` and reads the worked examples and `cancelled_by` from what it was shown; the
hidden-outcome twins stay identical before the firm notice with the new fields.
"""
import json
import unittest
from copy import deepcopy

import support  # noqa: F401
from supplychainworld import dynamic_verifier_v9 as vf9
from supplychainworld.agent_runner_v9 import POLICIES_V9, ViewTracker
from support.s01_v9 import V9, NativeAgent
from test_s01_v7_property import twin_of

FIXTURES = V9.fixtures()


def run(fixture, agent):
    sink = []
    runner = V9.runner(fixture['scenario'], fixture['horizon_days'])
    transcript = runner.run(agent)
    return transcript, runner._world


class AllTwentyFiveEpisodes(unittest.TestCase):
    def test_every_scripted_episode_completes_is_feasible_replays_and_leaks_nothing(self):
        n = 0
        for f in FIXTURES:
            for policy in POLICIES_V9:
                with self.subTest(fixture=f['fixture_id'], policy=policy):
                    transcript, world = run(f, V9.scripted(policy))
                    self.assertEqual(transcript['status'], 'complete')
                    report = vf9.verify_run(f['scenario'], world.history(), transcript, horizon_days=f['horizon_days'],
                                            scorecard=world.scorecard())
                    self.assertTrue(report.feasible, report.violations[:3])
                    ok, diffs = V9.replay(transcript, V9.factory(f['scenario'], f['horizon_days']))
                    self.assertTrue(ok, diffs)
                    views = [transcript['initial']['view']] + [a['view_before'] for a in transcript['attempts']]
                    self.assertEqual(vf9.check_observations_for_leaks(f['scenario'], [
                        {'state': v['state'], 'rules': v['rules'], 'lateness_cost': v['lateness_cost'],
                         'last_outcome': v['last_outcome']} for v in views]), [])
                    n += 1
        self.assertEqual(n, 25)


class AgentThroughJsonText(unittest.TestCase):
    """An agent that sees only JSON text, tracks changes itself, buys once on the alert and passes quiet days with days."""

    def _agent(self, seen):
        tracker, state = ViewTracker(), {'bought': False}

        def agent(observation):
            view = tracker.update(json.loads(json.dumps(observation)))
            seen.append(view)
            offers = view['rules'].get('recovery_offers')
            if offers and not state['bought'] and offers['expedite']['today']:
                state['bought'] = True
                return {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite', 'quantity': 1}, 'action_id': 'buy-1'}
            q = min(view['rules']['capacity'], view['state']['component_on_hand'],
                    max(0, view['state']['open_demand'] - view['state']['finished_on_hand']))
            if q and view['state']['scheduled_production'] is None:
                return {'tool': 'release_production', 'arguments': {'quantity': q}}
            return {'tool': 'advance_day', 'arguments': {'days': 2}}
        return agent

    def test_the_whole_run_is_feasible_replays_and_uses_days(self):
        for f in FIXTURES:
            with self.subTest(fixture=f['fixture_id']):
                seen = []
                transcript, world = run(f, NativeAgent(self._agent(seen)))
                self.assertEqual(transcript['status'], 'complete')
                self.assertTrue(any(a['tool'] == 'advance_day' and a['result'].get('days_advanced', 0) > 1
                                    for a in transcript['attempts']) or f['horizon_days'] <= 5)
                report = vf9.verify_run(f['scenario'], world.history(), transcript, horizon_days=f['horizon_days'],
                                        scorecard=world.scorecard())
                self.assertTrue(report.feasible, report.violations[:3])
                self.assertTrue(V9.replay(transcript, V9.factory(f['scenario'], f['horizon_days']))[0])
                for view in seen:
                    self.assertEqual(vf9.check_conventions(view['rules']['conventions']), [])
                    for row in view['state']['orders']:
                        self.assertIn(row['cancelled_by'], (None, 'world_rule'))

    def test_the_multitier_scenario_shows_a_world_cancellation_with_the_stated_cause(self):
        f = next(x for x in FIXTURES if x['fixture_id'] == 's09-multitier-cancel-10d')
        transcript, world = run(f, V9.scripted('maintain'))
        final = transcript['final_state']['orders']
        cancelled = [o for o in final if o['cancelled'] > 0]
        self.assertTrue(cancelled)
        self.assertTrue(all(o['cancelled_by'] == 'world_rule' for o in cancelled))
        self.assertTrue(all(o['cancelled_by'] is None for o in final if o['cancelled'] == 0))

    def test_hidden_outcome_twins_look_identical_before_the_notice_with_days_and_the_new_fields(self):
        for f in FIXTURES:
            sc = f['scenario']
            try:
                twin = V9.runner(twin_of(sc), f['horizon_days'])
            except ValueError:
                continue
            real = V9.runner(sc, f['horizon_days'])
            for runner in (real, twin):
                runner.attempt({'tool': 'advance_day', 'arguments': {'days': 1}})
            a, b = real.view(), twin.view()
            if not (a['state']['notices'] or b['state']['notices']):
                self.assertEqual(a, b)


if __name__ == '__main__':
    unittest.main()
