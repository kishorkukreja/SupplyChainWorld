import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld.agent_runner import ObservableRunner
from supplychainworld.agent_runner_v4 import (POLICIES_V4, ObservableRunnerV4, replay_v4, scripted_policy_v4)
from supplychainworld.dynamic import OperationalWorld
from supplychainworld.dynamic_v4 import OperationalWorldV4, ScenarioV4

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.4/scenarios.json').read_text())['fixtures']}


def factory(fid):
    f = FIX[fid]
    return lambda: OperationalWorldV4(f['horizon_days'], scenario=ScenarioV4(**f['scenario']))


def script(calls):
    it = iter(calls)
    return lambda view: next(it, None)


class ToolInterfaceTests(unittest.TestCase):
    def test_v01_runner_and_world_are_untouched(self):
        self.assertEqual(ObservableRunner(OperationalWorld(5)).run(lambda v: None)['status'], 'agent_stopped')
        with self.assertRaises(TypeError):
            ObservableRunner(factory('s04-sudden-5d')())
        with self.assertRaises(TypeError):
            ObservableRunnerV4(OperationalWorld(5))

class PolicyAndReplayTests(unittest.TestCase):

    def test_unknown_policy_is_rejected(self):
        with self.assertRaises(ValueError):
            scripted_policy_v4('clairvoyant')


if __name__ == '__main__':
    unittest.main()
