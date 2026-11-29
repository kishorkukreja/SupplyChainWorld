"""One-model-at-a-time runner for eval19-3: property, fuzz and end-to-end checks with mocked transports. No network, no key."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
from hypothesis import given, settings, strategies as st
from support.eval19_run_fixtures import KEY, full_plan, mock_routes

from supplychainworld import eval19_v3_run as er

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('run_model', ROOT / 'scripts' / 'run_eval19_v3_model.py')
rm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rm)
IDS = [m['id'] for m in full_plan()['models']]


def recs(state):
    return {p.name: json.loads(p.read_text()) for p in sorted((Path(state) / 's01').glob('*.json'))}


class Property(unittest.TestCase):
    @settings(max_examples=12, deadline=None, derandomize=True)
    @given(st.sampled_from(IDS))
    def test_filtered_plan_keeps_only_that_model_in_plan_order_and_still_passes_the_checks(self, model):
        full = full_plan()
        sub = rm.filter_plan(full, model)
        er.check_plan(sub)
        self.assertEqual(sub['queue'], [q for q in full['queue'] if q['model'] == model])
        self.assertEqual(len(sub['queue']), 10)
        self.assertEqual(len(full['queue']), 60)

    @settings(max_examples=30, deadline=None, derandomize=True)
    @given(st.one_of(st.text(max_size=40), st.none(), st.integers(), st.lists(st.text(max_size=5), max_size=3)))
    def test_fuzz_an_unknown_or_malformed_model_is_refused_cleanly(self, model):
        if model in IDS:
            return
        with self.assertRaises((er.PreflightError, TypeError)):
            rm.filter_plan(full_plan(), model)


class EndToEnd(unittest.TestCase):
    def test_two_models_in_turn_share_one_state_and_one_cap_and_match_a_single_full_run(self):
        plan = full_plan()
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            kw = dict(keys={'sarvam': KEY}, sleep=lambda s: None, min_interval=0.0, out=lambda *_: None)
            s1 = rm.run_model(plan, 'sarvam-105b', a, mock_routes(), **kw)
            self.assertEqual(s1['episodes_run_now'], 10)
            s2 = rm.run_model(plan, 'google/gemma-4-31b-it:free', a, mock_routes(), **kw)
            self.assertEqual(s2['episodes_run_now'], 10)
            self.assertGreaterEqual(s2['sarvam_inr_spent_total'], s1['sarvam_inr_spent_total'])
            used = json.loads((Path(a) / 'plan_used.json').read_text())
            self.assertEqual(used['plan_sha256'], plan['plan_sha256'])
            again = rm.run_model(plan, 'sarvam-105b', a, mock_routes(), **kw)
            self.assertEqual(again['episodes_run_now'], 0)
            # reference: the same two models through the original runner on the same plan shape
            ref = dict(plan, queue=[q for q in plan['queue'] if q['model'] in ('sarvam-105b', 'google/gemma-4-31b-it:free')])
            ref['plan_sha256'] = er.sha_plan(ref)
            er.run(ref, b, mock_routes(), **kw)
            ra, rb = recs(a), recs(b)
            self.assertEqual(sorted(ra), sorted(rb))
            for k in ra:
                self.assertEqual(ra[k]['grade'], rb[k]['grade'], k)
            for p in Path(a).rglob('*'):
                if p.is_file():
                    self.assertNotIn(KEY, p.read_text(), p.name)


class Refusals(unittest.TestCase):
    def run_script(self, *args):
        import os
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
        env.pop('SARVAM_API_KEY', None)
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / 'run_eval19_v3_model.py'), *args], capture_output=True, text=True,
                              env=env, timeout=120)

    def test_refuses_without_live_flag_and_with_unknown_model_and_without_key(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIn('--live', self.run_script('--model', 'sarvam-105b', '--state', d).stderr)
            self.assertIn('not in the plan', self.run_script('--model', 'nope', '--state', d, '--live').stderr)
            r = self.run_script('--model', 'sarvam-105b', '--state', d, '--live')
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse((Path(d) / 's01').exists())


if __name__ == '__main__':
    unittest.main()
