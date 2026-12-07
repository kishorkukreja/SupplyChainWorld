import unittest

from supplychainworld.dynamic import OperationalWorld


class OperationalWorldTests(unittest.TestCase):
    def run_policy(self, policy, releases):
        w = OperationalWorld()
        self.assertIn('delayed', w.snapshot()['notices'][0])
        self.assertTrue(w.choose_recovery(policy)['accepted'])
        closes = []
        for quantity in releases:
            self.assertTrue(w.release_production(quantity)['accepted'])
            w.close_day()
            closes.append(next(e['state'] for e in reversed(w.history()) if e['kind'] == 'day_close'))
        return w, closes

    def test_invalid_horizon_rejected(self):
        for invalid in (0, -1, 1.5, True, '10', None):
            with self.subTest(horizon=invalid), self.assertRaises(ValueError):
                OperationalWorld(horizon_days=invalid)


if __name__ == '__main__':
    unittest.main()
