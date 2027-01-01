"""The independent recount of run 31475b9c972a (scripts/analysis_s01_run_review.py) must agree with the run's own saved result.

The recount shares no code with the run's analysis, so agreement is evidence the numbers in docs/reviews/s01-benchmark-2-review.md are right."""
import importlib.util
import json
import unittest
from pathlib import Path

from hypothesis import given, strategies as st

import support  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'evidence' / 'harness-bare-check' / 'runs' / '31475b9c972a'


def load_module():
    spec = importlib.util.spec_from_file_location('analysis_s01_run_review', ROOT / 'scripts' / 'analysis_s01_run_review.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


A = load_module()


class AgreesWithTheRun(unittest.TestCase):
    def setUp(self):
        self.result = json.loads((RUN / 'result.json').read_text())
        self.eps = A.load()

    def test_the_pooled_difference_and_its_interval_match_the_runs_own(self):
        est, _ = A.pooled(A.pairs(self.eps))
        self.assertAlmostEqual(est, self.result['primary']['pooled_mean_diff'], places=4)
        lo, hi = A.bootstrap(A.pairs(self.eps))
        self.assertAlmostEqual(lo, self.result['primary']['interval_95'][0], delta=0.02)
        self.assertAlmostEqual(hi, self.result['primary']['interval_95'][1], delta=0.02)

    def test_the_complete_case_difference_matches(self):
        est, _ = A.pooled(A.pairs(self.eps, complete_case=True))
        self.assertAlmostEqual(est, self.result['primary']['complete_case']['pooled_mean_diff'], places=4)

    def test_per_model_counts_spend_and_scored_means_match(self):
        for model, profiles in self.result['per_model_profile'].items():
            for arm, want in profiles.items():
                cells = [A.cell(r) for r in self.eps if r['model'] == model and r['arm'] == arm]
                self.assertEqual(len(cells), want['episodes'])
                self.assertAlmostEqual(sum(c['inr'] for c in cells), want['inr'], places=3)
                self.assertEqual(sum(c['requests'] for c in cells), want['requests'])
                scored = [c['otif'] for c in cells if c['scored']]
                self.assertEqual(len(scored), want['scored'])
                self.assertAlmostEqual(A.mean(scored), want['mean_otif_orders_met'], places=3)

    def test_spend_with_the_probes_adds_up_to_the_runs_own_figure(self):
        rows = [json.loads(line) for line in (RUN / 'rows.jsonl').read_text().splitlines() if line.strip()]
        state = json.loads((RUN / 'state.json').read_text())
        self.assertAlmostEqual(sum(r.get('inr') or 0 for r in rows), (state.get('result') or state)['spent_inr_this_run'], places=2)


class Properties(unittest.TestCase):
    @given(st.lists(st.floats(-1, 1, allow_nan=False), min_size=1, max_size=12))
    def test_the_bootstrap_interval_is_ordered_and_stays_inside_the_data_range(self, ds):
        lo, hi = A.bootstrap({'m': [((i, 0), d) for i, d in enumerate(ds)]}, n=300)
        self.assertLessEqual(lo, hi)
        self.assertGreaterEqual(lo, min(ds) - 1e-9)
        self.assertLessEqual(hi, max(ds) + 1e-9)

    @given(st.lists(st.floats(-1, 1, allow_nan=False), min_size=1, max_size=12))
    def test_the_sign_flip_p_value_is_a_probability(self, ds):
        p = A.sign_flip_p({'m': [((i, 0), d) for i, d in enumerate(ds)]}, n=200)
        self.assertTrue(0 < p <= 1)


if __name__ == '__main__':
    unittest.main()
