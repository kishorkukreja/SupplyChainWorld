"""S01 v0.7 adapter for the shared audit helpers (see `s01_versions.py`; that file is not edited).

`V7` is a `Version` like the others, so the same generic property, mutation and fuzz suites run on it. Also holds the
generators and helpers the v0.7 tests share.
"""
from hypothesis import strategies as st

from supplychainworld import agent_runner_v7 as r7, dynamic_v7 as d7, dynamic_verifier_v7 as vf7

from support.s01_versions import SCENARIO_STRATEGIES, Version, _HID2, v3_scenarios


class NativeAgent:
    """Marks an agent that reads the changes-only observations itself (the scripted policies do, through a ViewTracker)."""

    def __init__(self, agent):
        self.agent = agent

    def __call__(self, observation):
        return self.agent(observation)


class FullViewRunnerV7(r7.ObservableRunnerV7):
    """The real v0.7 runner, for the generic suites that expect to read a full view.

    `run(agent)` still shows the agent the first observation in full and every later one as changes only; this class
    sits between the two: a `ViewTracker` rebuilds the full view from those observations, the rebuilt view is compared
    with the runner's own current view at EVERY step (so the generic suites also prove that the reconstruction is
    exact), and only then is the agent called with it."""

    def run(self, agent, *, reset=True):
        tracker = r7.ViewTracker()

        if isinstance(agent, NativeAgent):
            return super().run(agent, reset=reset)

        def rebuilt(observation):
            full = tracker.update(observation)
            if full != self.view():
                raise AssertionError('the full view rebuilt from the changes differs from the runner view')
            return agent(full)
        return super().run(rebuilt, reset=reset)


V7 = Version('v0.7', scenario_cls=d7.ScenarioV7, world_cls=d7.OperationalWorldV7, runner_cls=FullViewRunnerV7,
             replay=r7.replay_v7, scripted=lambda policy: NativeAgent(r7.scripted_policy_v7(policy)), policies=r7.POLICIES_V7, verify=vf7.verify_episode,
             fixtures_path='fixtures/dynamic/v0.7/scenarios.json', hidden_keys=_HID2,
             leaks=vf7.check_observations_for_leaks, multi_commit=True)
SCENARIOS_V7 = v3_scenarios().map(lambda pair: ({**pair[0], 'scenario_id': d7.opaque_label(pair[0])}, pair[1]))
SCENARIO_STRATEGIES['v0.7'] = SCENARIOS_V7
__all__ = ['V7', 'SCENARIOS_V7', 'FullViewRunnerV7', 'NativeAgent', 'st']
