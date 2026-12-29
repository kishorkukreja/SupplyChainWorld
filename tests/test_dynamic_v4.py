import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld.dynamic_v3 import OperationalWorldV3, ScenarioV3
from supplychainworld.dynamic_v4 import OperationalWorldV4, ScenarioV4

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.4/scenarios.json').read_text())['fixtures']}


def world(fid, **changes):
    f = FIX[fid]
    sc = deepcopy(f['scenario'])
    sc.update(changes)
    return OperationalWorldV4(f['horizon_days'], scenario=ScenarioV4(**sc))


def day(w, qty=None):
    """Release the largest feasible lot, then close the day."""
    s = w.snapshot()
    q = qty if qty is not None else min(4, s['component_on_hand'], max(0, s['open_demand'] - s['finished_on_hand']))
    assert w.release_production(q)['accepted']
    w.close_day()


def run(w, days, recoveries=()):
    """Apply (choice, quantity) recoveries on day 1, then run `days` days with maximal production."""
    for choice, qty in recoveries:
        assert w.choose_recovery(choice, qty)['accepted']
    for _ in range(days):
        day(w)
    return w.scorecard()


class ScenarioValidationTests(unittest.TestCase):

    def test_invalid_scenarios_are_rejected(self):
        base = deepcopy(FIX['s04-warned-delayed-10d']['scenario'])
        mt = deepcopy(FIX['s04-multitier-cancel-10d']['scenario'])
        bad = [dict(base, signal_day=2), dict(base, signal_level=60), dict(base, signal_level='extreme'),
               dict(base, signal_day=None, signal_level='high'), dict(base, delay_outcome='maybe'),
               dict(base, delay_outcome='none'), dict(base, delayed_arrival_day=3), dict(base, surprise=1),
               dict(base, signal_hint_pct=60), dict(base, expedite_card=[[1, 40, 1]]),
               dict(base, expedite_card=[[1, 45, 2]]),               # 45% of USD 10 is not a whole dollar
               dict(base, part_class='bespoke'), dict(base, salvage_pct_by_class={'standard': 60}),
               dict(base, salvage_pct_by_class={'standard': 60, 'custom': 101}), dict(base, base_unit_cost=0),
               dict(base, schema_version='2.0'),
               dict(base, orders=[dict(base['orders'][0], penalty_type='flat')]),
               dict(base, orders=[dict(base['orders'][0], penalty_rate=10001)]),
               dict(base, orders=[dict(base['orders'][0], penalty_cap_pct=101)]),
               dict(base, orders=[{k: v for k, v in base['orders'][0].items() if k != 'penalty_cap_pct'}]),
               dict(base, tiers=[dict(base['tiers'][0], on_shortfall='cancel_after')]),
               dict(mt, tiers=[mt['tiers'][0], {'tier': 'standard', 'weight': 1, 'on_shortfall': 'cancel_after',
                                                'cancel_day': 5}])]
        for sc in bad:
            with self.assertRaises(ValueError):
                ScenarioV4(**sc)
        with self.assertRaises(ValueError):
            OperationalWorldV4(3, scenario=ScenarioV4(**base))  # order due after the horizon
        with self.assertRaises(TypeError):
            OperationalWorldV4(5, scenario={})

    def test_levels_classes_and_terms_are_accepted(self):
        base = deepcopy(FIX['s04-warned-delayed-10d']['scenario'])
        for level in ('low', 'medium', 'high'):
            ScenarioV4(**dict(base, signal_level=level))
        for part in ('standard', 'custom'):
            ScenarioV4(**dict(base, part_class=part))
        for ptype, rate in (('percent_of_value', 150), ('fixed_per_unit', 6), ('per_unit_per_day', 2)):
            ScenarioV4(**dict(base, orders=[dict(base['orders'][0], penalty_type=ptype, penalty_rate=rate,
                                                 penalty_cap_pct=None)]))


class VersionTests(unittest.TestCase):
    def test_v4_scenarios_carry_the_round_three_values(self):
        for f in FIX.values():
            sc = f['scenario']
            self.assertEqual(sc['recovery_budget'], 40)
            self.assertEqual({o['penalty_cap_pct'] for o in sc['orders']}, {20})
            self.assertTrue(all(o['penalty_rate'] in (150, 6) for o in sc['orders']))     # 1.5% a day and the K1 fixed term
        self.assertEqual({o['penalty_rate'] for f in FIX.values() for o in f['scenario']['orders']
                          if o['penalty_type'] == 'percent_of_value'}, {150})

    def test_schema_versions_are_not_interchangeable_with_v03(self):
        sc = deepcopy(FIX['s04-sudden-5d']['scenario'])
        self.assertEqual(ScenarioV4(**sc).schema_version, '4.0')
        self.assertEqual(world('s04-sudden-5d').snapshot()['schema_version'], '4.0')
        self.assertEqual(run(world('s04-sudden-5d'), 5)['schema'], 'dyn-scorecard-4')
        with self.assertRaises(ValueError):
            ScenarioV4(**dict(sc, schema_version='3.0'))
        with self.assertRaises(TypeError):
            OperationalWorldV4(5, scenario=ScenarioV3(**sc))      # a v0.3 scenario object is not a v0.4 scenario

    def test_v03_family_is_unchanged_by_v04(self):
        v3 = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.3/scenarios.json').read_text())['fixtures']}
        w = OperationalWorldV3(5, scenario=ScenarioV3(**v3['s03-sudden-5d']['scenario']))
        self.assertEqual(w.observation()['rules']['recovery_offers']['alternate']['today']['unit_cost'], 13)


class PricingTests(unittest.TestCase):
    """v0.4 price basis (reviewer: compare premiums only): both expedite and alternate cost a percent premium on the base unit cost."""

class PenaltyTests(unittest.TestCase):
    def _maintain_penalty(self, fid='s04-sudden-5d', **order):
        sc = deepcopy(FIX[fid]['scenario'])
        sc['orders'][0].update(order)
        f = FIX[fid]
        w = OperationalWorldV4(f['horizon_days'], scenario=ScenarioV4(**sc))
        for _ in range(f['horizon_days']):
            day(w)
        return w.scorecard()

class SurplusConventionTests(unittest.TestCase):
    """UNRESOLVED ASSUMPTION (reviewer has not answered): the base cost of a recovery lot is cost-neutral and
    surplus created by an alternate buy earns no salvage, so buying surplus can never pay for itself."""

    SMALL = dict(orders=[dict(FIX['s04-sudden-5d']['scenario']['orders'][0], quantity=4)])

def strip(obs):
    obs = deepcopy(obs)
    obs['state'].pop('scenario_id')
    return obs


class SignalTests(unittest.TestCase):
    def test_warned_pair_declares_the_same_level_and_differs_only_in_the_hidden_outcome(self):
        a, b = FIX['s04-warned-delayed-10d']['scenario'], FIX['s04-warned-no-delay-10d']['scenario']
        self.assertEqual(a['signal_level'], b['signal_level'])
        self.assertIn(a['signal_level'], ('low', 'medium', 'high'))
        differing = {k for k in a if a[k] != b[k]}
        self.assertEqual(differing, {'scenario_id', 'delay_outcome', 'delayed_arrival_day'})

if __name__ == '__main__':
    unittest.main()
