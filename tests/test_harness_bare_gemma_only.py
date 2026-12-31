"""Issue #140: the plan for Gemma 4 alone (Sarvam), after run 2a117dd1ddcb stopped its probe at the INR 10 episode limit that the owner then removed.
No model call, no network call, no key."""
import copy
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_gate as gate
from supplychainworld import harness_sarvam_total as sat

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / 'evidence' / 'harness-bare-check'
PLAN = json.loads((CHECK / 'plan_gemma_1.json').read_text())
PREV = json.loads((CHECK / 'plan_of_run_2a117dd1ddcb.json').read_text())
ENV = {gate.PLAN_ENV: 'plan_gemma_1.json'}


class TheGemmaOnlyPlanFile(unittest.TestCase):
    def test_it_is_exactly_gemma_4_by_exact_id_on_sarvam_with_a_probe_first(self):
        self.assertEqual([(m['id'], m['provider']) for m in PLAN['models']], [('gemma4', 'sarvam')])
        self.assertEqual(PLAN['queue_length'], 11)
        self.assertEqual(PLAN['queue'], bc.build_queue(bc.GEMMA_ONLY_MODELS))
        self.assertEqual(PLAN['queue'][0]['kind'], 'probe')
        self.assertEqual({s['provider'] for s in PLAN['queue']}, {'sarvam'})
        self.assertNotIn('deepseek', json.dumps(PLAN['models']))

    def test_the_estimate_is_calibrated_by_the_measured_probe_and_labelled_an_estimate(self):
        pm = PLAN['estimate']['per_model']['gemma4']
        self.assertAlmostEqual(pm['inr_probe_est'], 7.97, delta=0.02)                  # the measured probe, a lower bound
        self.assertGreater(pm['inr_full_set_est'], pm['borrowed_counts_inr_full_set_est'])
        self.assertEqual(pm['calibration']['factor'], round(7.97 / pm['borrowed_counts_inr_probe_est'], 3))
        self.assertIn('85 to 250', pm['calibration']['range_guess_inr'])
        self.assertAlmostEqual(PLAN['spend']['expected_sarvam_inr'], pm['inr_probe_est'] + pm['inr_full_set_est'], delta=0.2)
        self.assertIn('NOT a measurement', PLAN['addendum']['cost_note'])

    def test_nothing_is_compared_and_it_says_what_it_follows(self):
        self.assertEqual(PLAN['limits_of_two_repeats']['compared_models'], [])
        self.assertEqual(PLAN['addendum']['of_run'], '2a117dd1ddcb')
        self.assertEqual(PLAN['addendum']['of_plan_sha256'], PREV['plan_sha256'])
        self.assertIn('not tested (not failed)', PLAN['addendum']['why'].replace('Gemma 4 was not tested (not failed)', 'not tested (not failed)'))

    def test_no_per_episode_money_limit_remains_but_the_total_and_the_pause_do(self):
        text = json.dumps(PLAN['spend']) + json.dumps(PLAN.get('limits', {}))
        self.assertNotIn('INR 10 of one episode', text)
        self.assertIn('10000', json.dumps(PLAN['spend']).replace('10000.0', '10000').replace(',', ''))
        self.assertIn('1.5', json.dumps(PLAN))

    def test_hash_doc_and_rebuild_agree(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        import harness_bare_plan as plan_script
        self.assertEqual(bc.plan_hash(PLAN), PLAN['plan_sha256'])
        doc = (ROOT / 'docs' / 'harness-bare-gemma-1-plan.md').read_text()
        self.assertEqual(re.search(r'plan_sha256: `([0-9a-f]{64})`', doc).group(1), PLAN['plan_sha256'])
        self.assertEqual(PLAN, plan_script.build(ledger_total=PLAN['spend']['ledger_total_at_plan_inr'], gemma_only=True))
        self.assertNotEqual(PLAN['plan_sha256'], PREV['plan_sha256'])
        self.assertTrue(gate.bound_ok(PLAN))
        self.assertEqual(PLAN['bound']['price_table_sha256'], sat.price_table_hash())

    @settings(max_examples=80, derandomize=True, suppress_health_check=list(HealthCheck), deadline=None)
    @given(st.sampled_from(['expected_sarvam_inr', 'ledger_total_at_plan_inr']), st.floats(min_value=0, max_value=1e6, allow_nan=False))
    def test_a_changed_spend_figure_changes_the_hash(self, key, value):
        p = copy.deepcopy(PLAN)
        if p['spend'].get(key) == value:
            return
        p['spend'][key] = value
        self.assertNotEqual(bc.plan_hash(p), PLAN['plan_sha256'])

    def test_the_run_that_stopped_the_probe_is_kept_unedited(self):
        state = json.loads((CHECK / 'runs' / '2a117dd1ddcb' / 'state.json').read_text())
        self.assertEqual(PREV['plan_sha256'], state['plan_sha256'])
        self.assertEqual(bc.plan_hash(PREV), PREV['plan_sha256'])


class ThePlanChoiceForThisPlan(unittest.TestCase):
    def test_it_is_a_listed_plan_with_its_own_document(self):
        self.assertEqual(gate.plan_path(ENV).name, 'plan_gemma_1.json')
        self.assertEqual(gate.doc_path(ENV).name, 'harness-bare-gemma-1-plan.md')
        with self.assertRaises(bc.BareCheckError):
            gate.plan_path({gate.PLAN_ENV: 'plan_gemma_2.json'})

    def test_a_go_for_another_plan_does_not_open_it_and_this_go_opens_no_other(self):
        other = json.loads((CHECK / 'plan_gemma_deepseek_1.json').read_text())
        with tempfile.TemporaryDirectory() as d:
            go = Path(d) / 'go.json'
            go.write_text(json.dumps({'message_id': 'm', 'plan_sha256': other['plan_sha256']}))
            self.assertFalse(gate.go_valid(go, env=ENV))
            go.write_text(json.dumps({'message_id': 'm', 'plan_sha256': PLAN['plan_sha256']}))
            self.assertTrue(gate.go_valid(go, env=ENV))
            self.assertFalse(gate.go_valid(go, env={gate.PLAN_ENV: 'plan_gemma_deepseek_1.json'}))

    def test_gemma_is_runnable_only_on_sarvam(self):
        self.assertIn('gemma4', {m['id'] for m in bc.RUNNABLE_MODELS})
        from supplychainworld import harness_model_shim as hm
        hm.Plan([{'id': 'gemma4', 'provider': 'sarvam'}])
        with self.assertRaises(hm.PlanError):
            hm.Plan([{'id': 'gemma4', 'provider': 'openrouter'}])


if __name__ == '__main__':
    unittest.main()
