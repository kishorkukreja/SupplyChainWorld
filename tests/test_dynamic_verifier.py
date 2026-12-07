import ast
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest

from supplychainworld import dynamic_verifier as dv
from supplychainworld.baselines import run_baseline
from supplychainworld.dynamic import OperationalWorld, SupplierDelayScenario

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = json.loads((ROOT / 'fixtures/dynamic/supplier-delay-inputs.json').read_text())['fixtures']
HAND = json.loads((ROOT / 'fixtures/dynamic/verifier-hand-ledgers.json').read_text())
LEDGER_KEYS = ('received', 'produced', 'shipped', 'components_close', 'finished_close',
               'delivered_total', 'penalty_total', 'spend_total', 'undelivered_assessed')


def fixture(fid):
    f = next(x for x in FIXTURES if x['fixture_id'] == fid)
    return f['scenario'], f['horizon_days']


def baseline(fid, policy, horizon=None):
    scenario, h = fixture(fid)
    r = run_baseline(OperationalWorld(horizon or h, scenario=SupplierDelayScenario(**scenario)), policy)
    return scenario, horizon or h, r


def verify(scenario, h, r, **kw):
    return dv.verify_episode(scenario, deepcopy(r.history), horizon_days=h, scorecard=deepcopy(r.scorecard), **kw)


def custom_world(fid='s01-five-day'):
    scenario, h = fixture(fid)
    return scenario, h, OperationalWorld(h, scenario=SupplierDelayScenario(**scenario))


def finish(world):
    while world.snapshot()['phase'] != 'complete':
        world.release_production(0)
        world.close_day()


def find(history, kind, nth=0):
    return [e for e in history if e['kind'] == kind][nth]


class AdversarialTests(unittest.TestCase):
    def assert_flags(self, scenario, h, history, code, **kw):
        rep = dv.verify_episode(scenario, history, horizon_days=h, **kw)
        self.assertFalse(rep.feasible)
        self.assertIn(code, rep.codes(), rep.violations)
        return rep

class IndependenceTests(unittest.TestCase):
    def test_verifier_does_not_import_the_simulator(self):
        src = (ROOT / 'src/supplychainworld/dynamic_verifier.py').read_text()
        names = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(('.' * node.level) + (node.module or ''))
        self.assertFalse([n for n in names if 'dynamic' in n.replace('dynamic_verifier', '') or 'baselines' in n], names)

if __name__ == '__main__':
    unittest.main()
