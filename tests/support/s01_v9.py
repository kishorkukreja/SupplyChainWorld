"""S01 v0.9 adapter for the shared audit helpers (see `s01_versions.py`; that file is not edited).

`V9` is a `Version` like the others, so the same generic property, mutation and fuzz suites run on it. Also holds the
generators and helpers the v0.9 tests share.
"""
from hypothesis import strategies as st

from supplychainworld import agent_runner_v9 as r9, dynamic_v9 as d9, dynamic_verifier_v9 as vf9

from support.s01_versions import SCENARIO_STRATEGIES, Version, _HID2, v3_scenarios


class NativeAgent:
    """Marks an agent that reads the changes-only observations itself (the scripted policies do, through a ViewTracker)."""

    def __init__(self, agent):
        self.agent = agent

    def __call__(self, observation):
        return self.agent(observation)


class FullViewRunnerV9(r9.ObservableRunnerV9):
    """The real v0.9 runner, for the generic suites that expect to read a full view.

    `run(agent)` still shows the agent the first observation in full and every later one as changes only; this class
    sits between the two: a `ViewTracker` rebuilds the full view from those observations, the rebuilt view is compared
    with the runner's own current view at EVERY step (so the generic suites also prove that the reconstruction is
    exact), and only then is the agent called with it."""

    def run(self, agent, *, reset=True):
        tracker = r9.ViewTracker()

        if isinstance(agent, NativeAgent):
            return super().run(agent, reset=reset)

        def rebuilt(observation):
            full = tracker.update(observation)
            if full != self.view():
                raise AssertionError('the full view rebuilt from the changes differs from the runner view')
            return agent(full)
        return super().run(rebuilt, reset=reset)


V9 = Version('v0.9', scenario_cls=d9.ScenarioV9, world_cls=d9.OperationalWorldV9, runner_cls=FullViewRunnerV9,
             replay=r9.replay_v9, scripted=lambda policy: NativeAgent(r9.scripted_policy_v9(policy)), policies=r9.POLICIES_V9, verify=vf9.verify_episode,
             fixtures_path='fixtures/dynamic/v0.9/scenarios.json', hidden_keys=_HID2,
             leaks=vf9.check_observations_for_leaks, multi_commit=True)
SCENARIOS_V9 = v3_scenarios().map(lambda pair: ({**pair[0], 'scenario_id': d9.opaque_label(pair[0])}, pair[1]))
SCENARIO_STRATEGIES['v0.9'] = SCENARIOS_V9
__all__ = ['V9', 'SCENARIOS_V9', 'FullViewRunnerV9', 'NativeAgent', 'st']
