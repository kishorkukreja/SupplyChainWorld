import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld.agent_runner import ObservableRunner
from supplychainworld.agent_runner_v3 import (POLICIES_V3, ObservableRunnerV3, replay_v3, scripted_policy_v3)
from supplychainworld.dynamic import OperationalWorld
from supplychainworld.dynamic_v3 import OperationalWorldV3, ScenarioV3

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.3/scenarios.json').read_text())['fixtures']}


def factory(fid):
    f = FIX[fid]
    return lambda: OperationalWorldV3(f['horizon_days'], scenario=ScenarioV3(**f['scenario']))


def script(calls):
    it = iter(calls)
    return lambda view: next(it, None)


class ToolInterfaceTests(unittest.TestCase):
    def test_v01_runner_and_world_are_untouched(self):
        self.assertEqual(ObservableRunner(OperationalWorld(5)).run(lambda v: None)['status'], 'agent_stopped')
        with self.assertRaises(TypeError):
            ObservableRunner(factory('s03-sudden-5d')())
        with self.assertRaises(TypeError):
            ObservableRunnerV3(OperationalWorld(5))

class PolicyAndReplayTests(unittest.TestCase):

    def test_unknown_policy_is_rejected(self):
        with self.assertRaises(ValueError):
            scripted_policy_v3('clairvoyant')


if __name__ == '__main__':
    unittest.main()
