import ast
import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld import dynamic_verifier_v4 as dv
from supplychainworld.agent_runner_v4 import POLICIES_V4, ObservableRunnerV4, scripted_policy_v4
from supplychainworld.dynamic_v4 import OperationalWorldV4, ScenarioV4

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.4/scenarios.json').read_text())['fixtures']}
HAND = json.loads((ROOT / 'fixtures/dynamic/v0.4/hand-ledgers.json').read_text())['fixtures']
LEDGER = ('received', 'produced', 'shipped', 'components_close', 'finished_close', 'delivered_total',
          'penalty_total', 'spend_total', 'cancelled_total')


def episode(fid, policy):
    f = FIX[fid]
    w = OperationalWorldV4(f['horizon_days'], scenario=ScenarioV4(**f['scenario']))
    ObservableRunnerV4(w).run(scripted_policy_v4(policy))
    return f, w.history(), w.scorecard()


def verify(f, history, card=None):
    return dv.verify_episode(f['scenario'], history, horizon_days=f['horizon_days'], scorecard=card)


class AdversarialTests(unittest.TestCase):
    def setUp(self):
        self.f, self.h, self.card = episode('s04-warned-delayed-10d', 'combo_on_alert')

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
        w = OperationalWorldV4(f['horizon_days'], scenario=ScenarioV4(**f['scenario']))
        t = ObservableRunnerV4(w).run(scripted_policy_v4(policy))
        return f, [{'state': a['view_before']['state'], 'rules': a['view_before']['rules'],
                    'last_outcome': a['view_before']['last_outcome']} for a in t['attempts']]

class IndependenceTests(unittest.TestCase):
    def test_verifier_does_not_import_the_simulator(self):
        src = (ROOT / 'src/supplychainworld/dynamic_verifier_v4.py').read_text()
        names = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(('.' * node.level) + (node.module or ''))
        self.assertEqual(names, {'dataclasses'})

    def _sabotage(self, fid, policy, true=None, world_cls=OperationalWorldV4, scenario_cls=ScenarioV4, **changes):
        # A world with a wrong rule still self-reports a scorecard; the verifier derives its own from the true scenario.
        f = FIX[fid]
        true_sc = deepcopy(f['scenario'])
        true_sc.update(true or {})
        sabotaged = deepcopy(true_sc)
        sabotaged.update(changes)
        w = world_cls(f['horizon_days'], scenario=scenario_cls(**sabotaged))
        ObservableRunnerV4(w).run(scripted_policy_v4(policy))
        return dv.verify_episode(true_sc, w.history(), horizon_days=f['horizon_days'], scorecard=w.scorecard())

    # A 4-unit order leaves the arriving primary lot as surplus, so salvage rules matter in these episodes.
    SMALL = {'orders': [dict(FIX['s04-sudden-5d']['scenario']['orders'][0], quantity=4)]}

if __name__ == '__main__':
    unittest.main()
