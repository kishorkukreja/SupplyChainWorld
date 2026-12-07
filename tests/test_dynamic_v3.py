import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld.dynamic_v3 import OperationalWorldV3, ScenarioV3

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.3/scenarios.json').read_text())['fixtures']}


def world(fid, **changes):
    f = FIX[fid]
    sc = deepcopy(f['scenario'])
    sc.update(changes)
    return OperationalWorldV3(f['horizon_days'], scenario=ScenarioV3(**sc))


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
    def test_fixtures_are_valid_and_deterministic(self):
        self.assertEqual(len(FIX), 5)
        for fid in FIX:
            self.assertEqual(world(fid).history(), world(fid).history())

    def test_invalid_scenarios_are_rejected(self):
        base = deepcopy(FIX['s03-warned-delayed-10d']['scenario'])
        mt = deepcopy(FIX['s03-multitier-cancel-10d']['scenario'])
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
                ScenarioV3(**sc)
        with self.assertRaises(ValueError):
            OperationalWorldV3(3, scenario=ScenarioV3(**base))  # order due after the horizon
        with self.assertRaises(TypeError):
            OperationalWorldV3(5, scenario={})

    def test_levels_classes_and_terms_are_accepted(self):
        base = deepcopy(FIX['s03-warned-delayed-10d']['scenario'])
        for level in ('low', 'medium', 'high'):
            ScenarioV3(**dict(base, signal_level=level))
        for part in ('standard', 'custom'):
            ScenarioV3(**dict(base, part_class=part))
        for ptype, rate in (('percent_of_value', 150), ('fixed_per_unit', 6), ('per_unit_per_day', 2)):
            ScenarioV3(**dict(base, orders=[dict(base['orders'][0], penalty_type=ptype, penalty_rate=rate,
                                                 penalty_cap_pct=None)]))


class PricingTests(unittest.TestCase):
    """Expedite is a percent premium on the base unit cost per unit moved earlier; alternate is base plus premium."""

    def test_unit_costs_follow_the_base_cost_and_the_premiums(self):
        w = world('s03-sudden-5d')
        offers = w.observation()['rules']['recovery_offers']
        self.assertEqual(offers['expedite']['today'], {'unit_cost': 4, 'premium_pct': 40, 'arrival_day': 2, 'max_units': 8})
        self.assertEqual(offers['alternate']['today'], {'unit_cost': 13, 'premium_pct': 30, 'arrival_day': 2, 'max_units': 8})
        day(w)
        offers = w.observation()['rules']['recovery_offers']
        self.assertEqual((offers['expedite']['today']['unit_cost'], offers['alternate']['today']['unit_cost']), (5, 14))
        self.assertEqual([r['unit_cost'] for r in offers['expedite']['rate_card']], [4, 5])
        self.assertEqual([r['unit_cost'] for r in offers['alternate']['rate_card']], [13, 14])

    def test_changing_the_base_cost_rescales_both_rate_cards(self):
        w = world('s03-sudden-5d', base_unit_cost=20)
        offers = w.observation()['rules']['recovery_offers']
        self.assertEqual((offers['expedite']['today']['unit_cost'], offers['alternate']['today']['unit_cost']), (8, 26))

class PenaltyTests(unittest.TestCase):
    def _maintain_penalty(self, fid='s03-sudden-5d', **order):
        sc = deepcopy(FIX[fid]['scenario'])
        sc['orders'][0].update(order)
        f = FIX[fid]
        w = OperationalWorldV3(f['horizon_days'], scenario=ScenarioV3(**sc))
        for _ in range(f['horizon_days']):
            day(w)
        return w.scorecard()

class TierAndCancellationTests(unittest.TestCase):

    def test_scorecard_requires_a_completed_episode(self):
        with self.assertRaises(ValueError):
            world('s03-sudden-5d').scorecard()


def strip(obs):
    obs = deepcopy(obs)
    obs['state'].pop('scenario_id')
    return obs


class SignalTests(unittest.TestCase):
    def test_warned_pair_declares_the_same_level_and_differs_only_in_the_hidden_outcome(self):
        a, b = FIX['s03-warned-delayed-10d']['scenario'], FIX['s03-warned-no-delay-10d']['scenario']
        self.assertEqual(a['signal_level'], b['signal_level'])
        self.assertIn(a['signal_level'], ('low', 'medium', 'high'))
        differing = {k for k in a if a[k] != b[k]}
        self.assertEqual(differing, {'scenario_id', 'delay_outcome', 'delayed_arrival_day'})

    def test_flipping_only_the_outcome_never_changes_what_is_shown_before_the_notice(self):
        base = deepcopy(FIX['s03-warned-delayed-10d']['scenario'])
        seen = []
        for outcome, arrival in (('delay', 6), ('delay', 9), ('none', None)):
            w = OperationalWorldV3(10, scenario=ScenarioV3(**dict(base, delay_outcome=outcome, delayed_arrival_day=arrival)))
            seen.append(json.dumps(strip(w.observation()), sort_keys=True))
        self.assertEqual(len(set(seen)), 1)

    def test_signal_carries_only_a_qualitative_level(self):
        o = world('s03-warned-delayed-10d').observation()
        sig = o['state']['signals'][0]
        self.assertEqual(set(sig), {'day', 'level', 'text'})
        self.assertEqual(sig['level'], 'medium')
        self.assertNotIn('%', json.dumps(sig))
        self.assertNotIn('hint_pct', json.dumps(o))
        event = next(e for e in world('s03-warned-delayed-10d').history() if e['kind'] == 'signal')
        self.assertEqual(event['details'], {'level': 'medium'})

    def test_signal_text_never_names_an_outcome(self):
        text = json.dumps(world('s03-warned-delayed-10d').observation()).lower()
        for w in ('delay_confirmed', 'revised', 'on_time_confirmed', 'will be delayed'):
            self.assertNotIn(w, text)

    def test_sudden_scenarios_have_no_signal_and_offers_follow_the_alert(self):
        s = world('s03-sudden-5d').observation()
        self.assertEqual(s['state']['signals'], [])
        self.assertIn('recovery_offers', s['rules'])     # the notice is already visible on day 1
        w = world('s03-warned-delayed-10d')
        self.assertIn('recovery_offers', w.observation()['rules'])  # the signal itself opens the rate card

    def test_premature_recovery_before_any_alert_is_rejected(self):
        w = world('s03-sudden-5d', notice_day=2, primary_promised_day=4, delayed_arrival_day=6,
                  expedite_card=[[1, 40, 2], [2, 50, 3], [3, 60, 5]], alternate_card=[[1, 30, 2], [2, 40, 3], [3, 50, 5]])
        r = w.choose_recovery('alternate', 1)
        self.assertFalse(r['accepted'])
        self.assertIn('no disruption alert', r['reason'])
        self.assertNotIn('recovery_offers', w.observation()['rules'])

    def test_snapshots_are_detached(self):
        w = world('s03-sudden-5d')
        snap = w.snapshot()
        snap['component_on_hand'] = 99
        snap['lots'][0]['quantity'] = 99
        w.history()
        self.assertEqual(w.snapshot()['component_on_hand'], 4)
        self.assertEqual(w.snapshot()['lots'][0]['quantity'], 8)


if __name__ == '__main__':
    unittest.main()
