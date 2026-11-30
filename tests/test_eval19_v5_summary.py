"""Pinned examples for the eval19-5 summary rules (hand-built records; the property and end-to-end tests are in the run test files)."""
import json
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401

from supplychainworld import eval19_v5_summary as sm

MET = {'net_cost': 10, 'otif_orders_met': 1, 'service_penalties': 0, 'cancelled_order_value': 0, 'unit_days_late': 0}


def rec(model, fx, repeat, commits=(), *, status='complete', valid=3, attempts=5, counts=None, provider='sarvam', stop=None):
    return {'model': model, 'fixture_id': fx, 'repeat': repeat, 'provider': provider,
            'sarvam_inr_this_episode': 1.5 if provider == 'sarvam' else None,
            'telemetry': {'calls': [], 'stop_reason': stop, 'model_calls': 3, 'http_requests': 3},
            'grade': {'status': status, 'completed': status == 'complete', 'attempts': attempts, 'valid_actions': valid,
                      'no_attempts': attempts == 0, 'metrics': dict(MET) if status == 'complete' else None,
                      'verifier_feasible': True, 'replay_reproduced': True, 'observation_leaks': [],
                      'recovery_commitments': [{'day': d, 'choice': c, 'quantity': q, 'accepted': True, 'reason': None} for d, c, q in commits],
                      'scenario_change_counts': counts or {}}}


def write(state, recs):
    d = Path(state) / 's01'
    d.mkdir(parents=True)
    for i, r in enumerate(recs):
        (d / ('r%d.json' % i)).write_text(json.dumps(r))


class Pinned(unittest.TestCase):
    def test_a_split_is_two_repeats_of_one_fixture_with_different_recovery_actions(self):
        recs = [rec('m', 'a', 1, [(2, 'expedite', 4)]), rec('m', 'a', 2, [(2, 'expedite', 4)]),
                rec('m', 'b', 1, [(2, 'expedite', 4)]), rec('m', 'b', 2, [(2, 'alternate', 4)]),
                rec('m', 'c', 1, []), rec('m', 'c', 2, [(3, 'expedite', 4)])]
        with tempfile.TemporaryDirectory() as d:
            write(d, recs)
            row = sm.scenario_counts(d)['m']
        self.assertEqual((row['split_pairs_compared'], row['split_pairs_differing']), (3, 2))

    def test_a_run_with_no_attempt_is_not_scored_and_shows_as_lost_to_the_cap_when_the_stop_was_truncated(self):
        r = rec('m', 'a', 1, status='agent_stopped', valid=0, attempts=0, stop='truncated',
                counts={'lost_to_output_cap': True, 'truncated_replies': 3})
        r['telemetry']['stop_reason'] = 'truncated'
        with tempfile.TemporaryDirectory() as d:
            write(d, [r])
            s = sm.summarize(d)
        row = s['scenario_counts']['m']
        self.assertEqual((row['scored'], row['no_attempts'], row['lost_to_output_cap'], row['truncated_stops'], row['cut_replies']),
                         (0, 1, 1, 1, 3))
        self.assertEqual(s['general']['total']['scored'], 0)

    def test_verdicts_follow_the_plan_rules_when_all_fifty_ran(self):
        five = {m: dict(sm._new(), ran=10, completed=8, lost_to_output_cap=1, episodes_with_final_day_scorecard_refusal=1)
                for m in sm.RUN3_MODELS}
        v = sm.verdicts(five)
        self.assertEqual(v['C1_completed_episodes'], {'run_3': 40, 'this_run': 40, 'verdict': 'unchanged'})
        self.assertEqual(v['C2_lost_to_output_cap']['verdict'], 'improved')       # 5 against 10
        self.assertEqual(v['C3_final_day_scorecard_refusals']['verdict'], 'improved')   # 5 against 12
        five['sarvam-105b']['lost_to_output_cap'] = 7
        self.assertEqual(sm.verdicts(five)['C2_lost_to_output_cap']['verdict'], 'worse')
        five['sarvam-105b']['integrity_failures'] = 1
        self.assertTrue(sm.verdicts(five)['integrity_gate']['verdict'].startswith('fail'))

    def test_usd_and_inr_are_kept_apart(self):
        recs = [rec('s', 'a', 1), rec('o', 'a', 1, provider='openrouter')]
        with tempfile.TemporaryDirectory() as d:
            write(d, recs)
            models = sm.summarize(d)['general']['models']
        self.assertEqual((models['s']['inr'], models['o']['inr']), (1.5, 0))
        self.assertEqual(models['s']['usd'], 0)


if __name__ == '__main__':
    unittest.main()
