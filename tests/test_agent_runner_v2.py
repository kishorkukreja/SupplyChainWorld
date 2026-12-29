import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld.agent_runner import ObservableRunner
from supplychainworld.agent_runner_v2 import (POLICIES_V2, ObservableRunnerV2, replay_v2, scripted_policy_v2)
from supplychainworld.dynamic import OperationalWorld
from supplychainworld.dynamic_v2 import OperationalWorldV2, ScenarioV2

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.2/scenarios.json').read_text())['fixtures']}


def factory(fid):
    f = FIX[fid]
    return lambda: OperationalWorldV2(f['horizon_days'], scenario=ScenarioV2(**f['scenario']))


def script(calls):
    it = iter(calls)
    return lambda view: next(it, None)


class ToolInterfaceTests(unittest.TestCase):
    def test_v01_runner_and_world_are_untouched(self):
        self.assertEqual(ObservableRunner(OperationalWorld(5)).run(lambda v: None)['status'], 'agent_stopped')
        with self.assertRaises(TypeError):
            ObservableRunner(factory('s02-sudden-5d')())
        with self.assertRaises(TypeError):
            ObservableRunnerV2(OperationalWorld(5))

class PolicyAndReplayTests(unittest.TestCase):

    def test_unknown_policy_is_rejected(self):
        with self.assertRaises(ValueError):
            scripted_policy_v2('clairvoyant')


if __name__ == '__main__':
    unittest.main()
