import json
from copy import deepcopy
from pathlib import Path
import unittest

from supplychainworld.agent_runner import ObservableRunner, replay, scripted_policy
from supplychainworld.dynamic import OperationalWorld, SupplierDelayScenario

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = {f['fixture_id']: f for f in
            json.loads((ROOT / 'fixtures/dynamic/supplier-delay-inputs.json').read_text())['fixtures']}


def make(fixture_id=None, **kw):
    if fixture_id is None:
        return OperationalWorld()
    f = FIXTURES[fixture_id]
    return OperationalWorld(f['horizon_days'], scenario=SupplierDelayScenario(**f['scenario']))


def scripted(*calls):
    it = iter(calls)
    return lambda view: next(it, None)


class RejectionTests(unittest.TestCase):
    def reject(self, calls, categories, fid=None):
        r = ObservableRunner(make(fid))
        t = r.run(scripted(*calls))
        self.assertEqual([a['category'] for a in t['attempts']], categories)
        for a in t['attempts']:
            if not a['accepted']:
                self.assertEqual(a['state_changes'], {})
                self.assertTrue(all(not e['accepted'] for e in a['events']))
        return t

class EpisodeTests(unittest.TestCase):

    def test_constructor_validation(self):
        with self.assertRaises(TypeError):
            ObservableRunner(object())
        with self.assertRaises(ValueError):
            scripted_policy('bogus')


if __name__ == '__main__':
    unittest.main()
