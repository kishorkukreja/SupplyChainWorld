"""Private validation runner (aggregates only, never traced): property, fuzz and end-to-end tests.

The Harbor trial itself needs Docker and is NOT exercised here (a gap, see docs/acceptance/s01-unseen-cases-traceability.md);
everything around it is, with a stand-in trial function and throwaway cases. No model is called.
"""
import glob
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import unseen_cases_v9 as uc, unseen_run_v9 as ur
from supplychainworld.lineage import PrivateStore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import harbor_private_run as script  # noqa: E402
from test_unseen_cases_v9 import SEED, built  # noqa: E402

GOOD_ENV = {'SCW_LANGFUSE': '0'}


def stand_in(case, profile, workdir):
    """Deterministic fake trial: the second profile meets one more order (when there is room) and costs 3 less."""
    n = len(case['scenario']['orders'])
    met = min(n, 1 + (profile == 'second'))
    return {'verdict': True, 'completed': True, 'otif_orders_met': met, 'net_cost': 40 - 3 * (profile == 'second')}


class TracingGuard(unittest.TestCase):
    def test_exactly_the_off_setting_passes(self):
        ur.assert_tracing_off(dict(GOOD_ENV))
        ur.assert_tracing_off({**GOOD_ENV, 'PATH': '/bin', 'SARVAM_API_KEY': 'x'})

    @settings(max_examples=200, deadline=None)
    @given(env=st.dictionaries(st.sampled_from(['SCW_LANGFUSE', 'LANGFUSE_PUBLIC_KEY', 'LANGFUSE_SECRET_KEY', 'LANGFUSE_HOST',
                                                'LANGFUSE_BASE_URL', 'PATH', 'X']),
                               st.sampled_from(['0', '1', '', 'off', 'false', 'OFF', ' 0', 'no', 'http://x', 'k'])))
    def test_any_environment_other_than_explicit_zero_without_langfuse_variables_is_refused(self, env):
        allowed = env.get('SCW_LANGFUSE') == '0' and not any(k.startswith('LANGFUSE_') for k in env)
        if allowed:
            ur.assert_tracing_off(env)
        else:
            with self.assertRaises(ur.TracingNotOff):
                ur.assert_tracing_off(env)

    def test_unset_means_refuse_because_unset_now_means_on(self):
        with self.assertRaises(ur.TracingNotOff):
            ur.assert_tracing_off({})


class DefaultOnSwitch(unittest.TestCase):
    def test_a_newer_switch_that_would_send_also_stops_the_run(self):
        import types
        fake = types.ModuleType('supplychainworld.tracing_v3')
        fake.tracing_client = lambda env=None: object()
        sys.modules['supplychainworld.tracing_v3'] = fake
        try:
            with self.assertRaises(ur.TracingNotOff):
                ur.assert_tracing_off(dict(GOOD_ENV))
            fake.tracing_client = lambda env=None: None
            ur.assert_tracing_off(dict(GOOD_ENV))
            fake.tracing_client = lambda env=None: 1 / 0
            with self.assertRaises(ur.TracingNotOff):
                ur.assert_tracing_off(dict(GOOD_ENV))
        finally:
            del sys.modules['supplychainworld.tracing_v3']


class Aggregation(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(n_cases=st.integers(1, 6), repeats=st.integers(1, 3), data=st.data())
    def test_aggregate_equals_an_independent_count_and_carries_no_case_text(self, n_cases, repeats, data):
        cases = [{'case_id': f'uv-secret{i}', 'scenario': {'orders': [{'order_id': 'ZZ%d' % k} for k in range(data.draw(st.integers(1, 4)))]}}
                 for i in range(n_cases)]
        agg = ur.run_private(cases, ['first', 'second'], stand_in, workdir='/nonexistent', repeats=repeats)
        for p in ('first', 'second'):
            met = sum(stand_in(c, p, None)['otif_orders_met'] for c in cases) * repeats
            self.assertEqual(agg['profiles'][p]['orders_met'], met)
            self.assertEqual(agg['profiles'][p]['episodes'], n_cases * repeats)
            self.assertEqual(agg['profiles'][p]['orders_total'], sum(len(c['scenario']['orders']) for c in cases) * repeats)
        text = json.dumps(agg)
        self.assertNotIn('uv-secret', text)
        self.assertNotIn('ZZ', text)
        self.assertEqual(agg['pairs'], n_cases * repeats)

    @settings(max_examples=150, deadline=None)
    @given(result=st.one_of(st.none(), st.integers(), st.text(max_size=20), st.lists(st.integers(), max_size=3),
                            st.dictionaries(st.text(max_size=6), st.one_of(st.none(), st.integers(-5, 50), st.text(max_size=5), st.booleans()),
                                            max_size=6)))
    def test_any_trial_result_is_absorbed_and_unscored_counts_as_zero(self, result):
        agg = ur.run_private([{'case_id': 'c', 'scenario': {'orders': [1, 2]}}], ['p'], lambda c, p, w: result, workdir='/x')
        p = agg['profiles']['p']
        self.assertEqual(p['episodes'], 1)
        self.assertEqual(p['episodes'] - p['no_verdict'] <= 1, True)
        self.assertGreaterEqual(p['orders_met'], 0)
        self.assertLessEqual(p['orders_met'], p['orders_total'] + 50)        # a lying trial can't break the shape
        if p['no_verdict']:
            self.assertEqual(p['orders_met'], 0)

    def test_a_trial_that_raises_is_counted_and_its_message_is_dropped(self):
        def boom(case, profile, workdir):
            raise RuntimeError('order O1 of case uv-abc failed')
        agg = ur.run_private([{'case_id': 'uv-abc', 'scenario': {'orders': [1]}}], ['p'], boom, workdir='/x')
        self.assertEqual(agg['profiles']['p']['no_verdict'], 1)
        self.assertNotIn('uv-abc', json.dumps(agg))

    def test_bad_arguments_are_refused(self):
        for args in (([], ['p'], 1), ([{'scenario': {'orders': [1]}}], [], 1), ([{'scenario': {'orders': [1]}}], ['p'], 0)):
            with self.assertRaises(ValueError):
                ur.run_private(args[0], args[1], stand_in, workdir='/x', repeats=args[2])

    def test_write_aggregate_refuses_unknown_keys_and_unsafe_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o700)
            with self.assertRaises(ValueError):
                ur.write_aggregate(Path(tmp) / 'a.json', {'schema': 'x', 'rows': []}, ROOT)
            with self.assertRaises(ur.UnsafePath):
                ur.write_aggregate(ROOT / 'a.json', {'schema': 'x'}, ROOT)
            with self.assertRaises(ur.UnsafePath):
                ur.assert_private_path('/mnt/project-files/x', ROOT)
            open_dir = Path(tmp) / 'open'
            open_dir.mkdir()
            os.chmod(open_dir, 0o755)
            with self.assertRaises(ur.UnsafePath):
                ur.assert_private_path(open_dir, ROOT)


class EndToEnd(unittest.TestCase):
    def _store(self, tmp):
        cases, answers, _ = built()
        store = PrivateStore(Path(tmp) / 'store', ROOT)
        uc.write_private(store, cases, answers, {'kinds': []})
        return cases

    def test_whole_run_prints_counts_only_writes_only_aggregates_and_deletes_its_work_folder(self):
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), 'scw-private-run-*')))
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o700)
            cases = self._store(tmp)
            agg_path = Path(tmp) / 'agg.json'
            seen_dirs = []

            def trial(case, profile, workdir):
                seen_dirs.append(workdir)
                (Path(workdir) / 'transcript.txt').write_text(json.dumps(case))      # a trial may leave private files behind
                return stand_in(case, profile, workdir)
            env = {**os.environ, 'SCW_LANGFUSE': '0', 'SCW_TEST_SEED': SEED}
            for k in [k for k in env if k.startswith('LANGFUSE_')]:
                del env[k]
            old = os.environ.copy()
            os.environ.clear()
            os.environ.update(env)
            try:
                import io
                from contextlib import redirect_stdout, redirect_stderr
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = script.main(['--seed-env', 'SCW_TEST_SEED', '--store', str(Path(tmp) / 'store'), '--profile', 'first',
                                        '--profile', 'second', '--standin', 'play', '--aggregate', str(agg_path)], run_trial=trial)
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(code, 0, err.getvalue())
            printed = json.loads(out.getvalue())
            self.assertEqual(set(printed), {'cases', 'episodes', 'fingerprint'})
            self.assertEqual(printed['episodes'], len(cases) * 2)
            agg = json.loads(agg_path.read_text())
            self.assertEqual(agg['fingerprint'], uc.set_fingerprint(cases, SEED))
            self.assertEqual(agg['profile_names'], ['first', 'second'])
            blob = out.getvalue() + err.getvalue() + agg_path.read_text()
            for c in cases:
                for s in (c['case_id'], c['scenario']['scenario_id']):
                    self.assertNotIn(s, blob)
            self.assertTrue(seen_dirs and not any(Path(d).exists() for d in seen_dirs))      # work folder deleted
        self.assertEqual(set(glob.glob(os.path.join(tempfile.gettempdir(), 'scw-private-run-*'))), before)

    def test_it_refuses_to_start_when_tracing_could_send_and_touches_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o700)
            self._store(tmp)
            agg_path = Path(tmp) / 'agg.json'
            calls = []
            args = ['--seed-env', 'SCW_TEST_SEED', '--store', str(Path(tmp) / 'store'), '--profile', 'first', '--standin', 'play',
                    '--aggregate', str(agg_path)]
            old = os.environ.copy()
            try:
                for bad in ({'SCW_LANGFUSE': '1'}, {}, {'SCW_LANGFUSE': '0', 'LANGFUSE_PUBLIC_KEY': 'pk'}):
                    os.environ.clear()
                    os.environ.update({k: v for k, v in old.items() if k != 'SCW_LANGFUSE' and not k.startswith('LANGFUSE_')})
                    os.environ.update({'SCW_TEST_SEED': SEED, **bad})
                    import io
                    from contextlib import redirect_stderr
                    with redirect_stderr(io.StringIO()):
                        self.assertEqual(script.main(args, run_trial=lambda *a: calls.append(a)), 2)
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(calls, [])
            self.assertFalse(agg_path.exists())

    def test_a_store_or_aggregate_inside_the_repository_is_refused(self):
        old = os.environ.copy()
        try:
            os.environ.update({'SCW_LANGFUSE': '0', 'SCW_TEST_SEED': SEED})
            import io
            from contextlib import redirect_stderr
            with redirect_stderr(io.StringIO()):
                self.assertEqual(script.main(['--seed-env', 'SCW_TEST_SEED', '--store', str(ROOT / 'x'), '--profile', 'p', '--standin', 'play',
                                              '--aggregate', '/tmp/agg-never.json'], run_trial=stand_in), 2)
                self.assertEqual(script.main(['--seed-env', 'SCW_TEST_SEED', '--store', '/tmp/none', '--profile', 'p', '--standin', 'play',
                                              '--aggregate', str(ROOT / 'agg.json')], run_trial=stand_in), 2)
        finally:
            os.environ.clear()
            os.environ.update(old)
        self.assertFalse((ROOT / 'agg.json').exists() or (ROOT / 'x').exists())


if __name__ == '__main__':
    unittest.main()
