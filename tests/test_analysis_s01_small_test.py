"""Issue #174: the recount of the small test (scripts/analysis_s01_small_test.py) agrees with the run's own committed result, and the committed numbers file
equals a fresh recount. No model call."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import analysis_s01_small_test as a  # noqa: E402

import support  # noqa: F401,E402


class Recount(unittest.TestCase):
    def test_the_recount_matches_the_runs_own_per_model_totals(self):
        result = json.loads((a.RUN / 'result.json').read_text())
        mine = a.tables(a.rows())['per_model_arm']
        for model, arms in result['per_model_profile'].items():
            for arm, v in arms.items():
                got = mine['%s|%s' % (a.short(model), arm)]
                self.assertEqual(got['episodes'], v['episodes'])
                self.assertEqual(got['requests'], v['requests'])
                self.assertAlmostEqual(got['inr'], v['inr'], places=3)
                self.assertAlmostEqual(got['mean_net_cost'], v['mean_net_cost'], places=2)
                self.assertAlmostEqual(got['mean_unit_days_late'], v['mean_unit_days_late'], places=2)
                self.assertEqual(got['invalid_actions'], v['invalid_actions'])

    def test_the_committed_numbers_file_holds_the_same_tables(self):
        doc = json.loads((ROOT / 'docs' / 'reviews' / 's01-small-test-1-numbers.json').read_text())
        fresh = a.tables(a.rows())
        self.assertEqual(doc['per_model_arm'], fresh['per_model_arm'])
        self.assertEqual(doc['per_model_case_arm'], fresh['per_model_case_arm'])

    def test_every_case_cell_has_two_games_and_no_reply_text_is_in_the_numbers(self):
        doc = json.loads((ROOT / 'docs' / 'reviews' / 's01-small-test-1-numbers.json').read_text())
        self.assertTrue(all(v['episodes'] == 2 for v in doc['per_model_case_arm'].values()))
        self.assertNotIn('content', json.dumps(doc))
        self.assertEqual(sum(v['episodes'] for v in doc['per_model_arm'].values()), 32)


if __name__ == '__main__':
    unittest.main()
