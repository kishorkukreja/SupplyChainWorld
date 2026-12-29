import ast
import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld import dynamic_verifier_v3 as dv
from supplychainworld.agent_runner_v3 import POLICIES_V3, ObservableRunnerV3, scripted_policy_v3
from supplychainworld.dynamic_v3 import OperationalWorldV3, ScenarioV3

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.3/scenarios.json').read_text())['fixtures']}
HAND = json.loads((ROOT / 'fixtures/dynamic/v0.3/hand-ledgers.json').read_text())['fixtures']
LEDGER = ('received', 'produced', 'shipped', 'components_close', 'finished_close', 'delivered_total',
          'penalty_total', 'spend_total', 'cancelled_total')


def episode(fid, policy):
    f = FIX[fid]
    w = OperationalWorldV3(f['horizon_days'], scenario=ScenarioV3(**f['scenario']))
    ObservableRunnerV3(w).run(scripted_policy_v3(policy))
    return f, w.history(), w.scorecard()


def verify(f, history, card=None):
    return dv.verify_episode(f['scenario'], history, horizon_days=f['horizon_days'], scorecard=card)


class AdversarialTests(unittest.TestCase):
    def setUp(self):
        self.f, self.h, self.card = episode('s03-warned-delayed-10d', 'combo_on_alert')

    def alert_at(self, h):
        return next(i for i, e in enumerate(h) if e['kind'] == 'day_open' and (e['state']['signals'] or e['state']['notices']))

    def insert(self, h, calls):
        i = self.alert_at(h)
        for k, d in enumerate(calls):
            h.insert(i + 1 + k, {'day': h[i]['day'], 'kind': 'recovery', 'details': d, 'accepted': True,
                                 'reason': None, 'state': deepcopy(h[i]['state'])})

class LeakScanTests(unittest.TestCase):
    def observations(self, fid, policy):
        f = FIX[fid]
        w = OperationalWorldV3(f['horizon_days'], scenario=ScenarioV3(**f['scenario']))
        t = ObservableRunnerV3(w).run(scripted_policy_v3(policy))
        return f, [{'state': a['view_before']['state'], 'rules': a['view_before']['rules'],
                    'last_outcome': a['view_before']['last_outcome']} for a in t['attempts']]

class IndependenceTests(unittest.TestCase):
    def test_verifier_does_not_import_the_simulator(self):
        src = (ROOT / 'src/supplychainworld/dynamic_verifier_v3.py').read_text()
        names = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(('.' * node.level) + (node.module or ''))
        self.assertEqual(names, {'dataclasses'})

    def _sabotage(self, fid, policy, **changes):
        # A world with a wrong rule still self-reports a scorecard; the verifier derives its own from the true scenario.
        f = FIX[fid]
        sabotaged = deepcopy(f['scenario'])
        sabotaged.update(changes)
        w = OperationalWorldV3(f['horizon_days'], scenario=ScenarioV3(**sabotaged))
        ObservableRunnerV3(w).run(scripted_policy_v3(policy))
        return dv.verify_episode(f['scenario'], w.history(), horizon_days=f['horizon_days'], scorecard=w.scorecard())

if __name__ == '__main__':
    unittest.main()
