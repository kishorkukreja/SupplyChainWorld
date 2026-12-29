import json
import unittest
from copy import deepcopy
from pathlib import Path

from supplychainworld.baselines import run_baseline
from supplychainworld.dynamic import OperationalWorld
from supplychainworld.dynamic_v2 import OperationalWorldV2, ScenarioV2

ROOT = Path(__file__).resolve().parents[1]
FIX = {f['fixture_id']: f for f in json.loads((ROOT / 'fixtures/dynamic/v0.2/scenarios.json').read_text())['fixtures']}


def world(fid, **changes):
    f = FIX[fid]
    sc = deepcopy(f['scenario'])
    sc.update(changes)
    return OperationalWorldV2(f['horizon_days'], scenario=ScenarioV2(**sc))


def day(w, qty=None):
    """Release the largest feasible lot, then close the day."""
    s = w.snapshot()
    q = qty if qty is not None else min(4, s['component_on_hand'], max(0, s['open_demand'] - s['finished_on_hand']))
    assert w.release_production(q)['accepted']
    w.close_day()


class ScenarioValidationTests(unittest.TestCase):
    def test_fixtures_are_valid_and_deterministic(self):
        self.assertEqual(len(FIX), 4)
        for fid in FIX:
            self.assertEqual(world(fid).history(), world(fid).history())

    def test_invalid_scenarios_are_rejected(self):
        base = deepcopy(FIX['s02-warned-delayed-10d']['scenario'])
        bad = [dict(base, signal_day=2), dict(base, signal_hint_pct=101), dict(base, delay_outcome='maybe'),
               dict(base, delay_outcome='none'), dict(base, delayed_arrival_day=3), dict(base, surprise=1),
               dict(base, expedite_curve=[[1, 3, 1]]), dict(base, schema_version='1.0'),
               dict(base, orders=[dict(base['orders'][0], penalty_type='flat')]),
               dict(base, orders=[dict(base['orders'][0], penalty_rate=101)]),
               dict(base, tiers=[dict(base['tiers'][0], on_shortfall='cancel_after')])]
        for sc in bad:
            with self.assertRaises(ValueError):
                ScenarioV2(**sc)
        with self.assertRaises(ValueError):
            OperationalWorldV2(3, scenario=ScenarioV2(**base))  # order due after the horizon
        with self.assertRaises(TypeError):
            OperationalWorldV2(5, scenario={})


class ParityAndPenaltyTests(unittest.TestCase):

    def _maintain_penalty(self, **order):
        sc = deepcopy(FIX['s02-sudden-5d']['scenario'])
        sc['orders'][0].update(order)
        w = OperationalWorldV2(5, scenario=ScenarioV2(**sc))
        for _ in range(5):
            day(w)
        return w.scorecard()

class RecoveryTests(unittest.TestCase):
    def test_partial_expedite_splits_the_lot(self):
        w = world('s02-sudden-5d')
        self.assertTrue(w.choose_recovery('expedite', 3)['accepted'])
        lots = {x['lot_id']: x for x in w.snapshot()['lots']}
        self.assertEqual((lots['primary']['quantity'], lots['primary']['arrival_day']), (5, 4))
        self.assertEqual((lots['exp1']['quantity'], lots['exp1']['arrival_day']), (3, 2))
        self.assertEqual(w.snapshot()['incremental_spend'], 9)

    def test_combined_actions_and_revisit_at_rising_cost(self):
        w = world('s02-sudden-5d', recovery_budget=100)
        self.assertTrue(w.choose_recovery('expedite', 4)['accepted'])      # 4 x 3
        self.assertTrue(w.choose_recovery('alternate', 4)['accepted'])     # 4 x 5
        day(w)
        self.assertTrue(w.choose_recovery('expedite', 4)['accepted'])      # revisit on day 2: 4 x 4
        c = w.snapshot()['commitments']
        self.assertEqual([(x['day'], x['choice'], x['unit_cost'], x['cost']) for x in c],
                         [(1, 'expedite', 3, 12), (1, 'alternate', 5, 20), (2, 'expedite', 4, 16)])
        self.assertEqual(w.snapshot()['incremental_spend'], 48)

    def test_budget_is_enforced_across_commitments(self):
        w = world('s02-sudden-5d')
        self.assertTrue(w.choose_recovery('expedite', 8)['accepted'])      # 24
        before = w.snapshot()
        r = w.choose_recovery('alternate', 4)                              # +20 = 44 > 40
        self.assertEqual((r['accepted'], 'budget' in r['reason']), (False, True))
        self.assertEqual(w.snapshot(), before)
        self.assertTrue(w.choose_recovery('alternate', 3)['accepted'])     # +15 = 39

    def test_invalid_recovery_is_rejected_without_mutation(self):
        w = world('s02-sudden-5d')
        before = w.snapshot()
        for args in (('maintain', 1), ('expedite', 0), ('expedite', -1), ('expedite', 1.5), ('expedite', 9),
                     ('alternate', 9), ('buy', 1), ('expedite', None)):
            self.assertFalse(w.choose_recovery(*args)['accepted'], args)
        self.assertEqual(w.snapshot(), before)
        self.assertEqual(sum(1 for e in w.history() if e['kind'] == 'recovery' and not e['accepted']), 8)

    def test_window_closes_and_expedite_needs_a_benefit(self):
        w = world('s02-sudden-5d')
        day(w)
        day(w, 0)  # day 2 closes with nothing released
        r = w.choose_recovery('alternate', 1)  # day 3: no rate-card row
        self.assertFalse(r['accepted'])
        self.assertIn('window', r['reason'])
        # Warned, no delay: on day 2 an expedite would arrive no earlier than the confirmed day 3.
        n = world('s02-warned-no-delay-10d')
        day(n)
        self.assertFalse(n.choose_recovery('expedite', 1)['accepted'])
        self.assertTrue(n.choose_recovery('alternate', 1)['accepted'])

    def test_alternate_supplier_availability_is_cumulative(self):
        w = world('s02-warned-delayed-10d', recovery_budget=200)
        self.assertTrue(w.choose_recovery('alternate', 5)['accepted'])
        self.assertFalse(w.choose_recovery('alternate', 4)['accepted'])
        self.assertTrue(w.choose_recovery('alternate', 3)['accepted'])
        self.assertFalse(w.choose_recovery('alternate', 1)['accepted'])

    def test_production_and_closed_episode_rules(self):
        w = world('s02-sudden-5d')
        self.assertFalse(w.release_production(5)['accepted'])      # capacity 4
        self.assertFalse(w.release_production(-1)['accepted'])
        self.assertTrue(w.release_production(4)['accepted'])
        self.assertFalse(w.release_production(1)['accepted'])      # already released
        w.close_day()
        self.assertFalse(w.release_production(1)['accepted'])      # no components
        for _ in range(4):
            day(w, 0)
        self.assertEqual(w.snapshot()['phase'], 'complete')
        for call in (lambda: w.close_day(), lambda: w.release_production(0), lambda: w.choose_recovery('alternate', 1)):
            self.assertFalse(call()['accepted'])


class TierAndCancellationTests(unittest.TestCase):

    def test_scorecard_requires_a_completed_episode(self):
        with self.assertRaises(ValueError):
            world('s02-sudden-5d').scorecard()


class SignalTests(unittest.TestCase):
    def _until_notice(self, fid):
        w = world(fid)
        obs = [w.observation()]
        day(w)
        obs.append(w.observation())
        return obs[0], obs[1]

    def test_warned_pair_is_identical_until_the_firm_notice(self):
        a0, _ = self._until_notice('s02-warned-delayed-10d')
        b0, _ = self._until_notice('s02-warned-no-delay-10d')
        for o in (a0, b0):
            o['state'].pop('scenario_id')
        self.assertEqual(a0, b0)
        self.assertEqual(a0['state']['signals'][0]['hint_pct'], 60)
        self.assertEqual(a0['state']['notices'], [])

    def test_resolution_differs_only_at_the_firm_notice(self):
        _, a1 = self._until_notice('s02-warned-delayed-10d')
        _, b1 = self._until_notice('s02-warned-no-delay-10d')
        self.assertEqual(a1['state']['notices'][0]['kind'], 'delay_confirmed')
        self.assertEqual(b1['state']['notices'][0]['kind'], 'on_time_confirmed')

    def test_signal_text_never_names_an_outcome(self):
        o, _ = self._until_notice('s02-warned-delayed-10d')
        text = json.dumps(o).lower()
        for w in ('delay_confirmed', 'revised', 'on_time_confirmed', 'will be delayed'):
            self.assertNotIn(w, text)

    def test_sudden_scenarios_have_no_signal_and_offers_follow_the_alert(self):
        s = world('s02-sudden-5d').observation()
        self.assertEqual(s['state']['signals'], [])
        self.assertIn('recovery_offers', s['rules'])     # the notice is already visible on day 1
        w = world('s02-warned-delayed-10d')
        self.assertIn('recovery_offers', w.observation()['rules'])  # the signal itself opens the rate card

    def test_premature_recovery_before_any_alert_is_rejected(self):
        w = world('s02-sudden-5d', notice_day=2, primary_promised_day=4, delayed_arrival_day=6,
                  expedite_curve=[[1, 3, 2], [2, 4, 3], [3, 5, 5]], alternate_curve=[[1, 5, 2], [2, 6, 3], [3, 7, 5]])
        r = w.choose_recovery('alternate', 1)
        self.assertFalse(r['accepted'])
        self.assertIn('no disruption alert', r['reason'])
        self.assertNotIn('recovery_offers', w.observation()['rules'])

    def test_snapshots_are_detached(self):
        w = world('s02-sudden-5d')
        snap = w.snapshot()
        snap['component_on_hand'] = 99
        snap['lots'][0]['quantity'] = 99
        w.history()
        self.assertEqual(w.snapshot()['component_on_hand'], 4)
        self.assertEqual(w.snapshot()['lots'][0]['quantity'], 8)


if __name__ == '__main__':
    unittest.main()
