"""S01 v0.7 adapter for the shared audit helpers (see `s01_versions.py`; that file is not edited).

`V7` is a `Version` like the others, so the same generic property, mutation and fuzz suites run on it. Also holds the
generators and helpers the v0.7 tests share.
"""
from hypothesis import strategies as st

from supplychainworld import agent_runner_v7 as r7, dynamic_v7 as d7, dynamic_verifier_v7 as vf7

from support.s01_versions import SCENARIO_STRATEGIES, Version, _HID2, v3_scenarios

V7 = Version('v0.7', scenario_cls=d7.ScenarioV7, world_cls=d7.OperationalWorldV7, runner_cls=r7.ObservableRunnerV7,
             replay=r7.replay_v7, scripted=r7.scripted_policy_v7, policies=r7.POLICIES_V7, verify=vf7.verify_episode,
             fixtures_path='fixtures/dynamic/v0.7/scenarios.json', hidden_keys=_HID2,
             leaks=vf7.check_observations_for_leaks, multi_commit=True)
SCENARIOS_V7 = v3_scenarios().map(lambda pair: ({**pair[0], 'scenario_id': d7.opaque_label(pair[0])}, pair[1]))
SCENARIO_STRATEGIES['v0.7'] = SCENARIOS_V7
__all__ = ['V7', 'SCENARIOS_V7', 'st']
