"""Fuzz tests for the eval19-5 run: malformed roster, plan and record inputs, and hostile or broken providers. No network, no key."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from support.eval19_v5_run_fixtures import KEY, constant, full_plan, mock_routes, small_plan

from supplychainworld import eval19 as ev
from supplychainworld import eval19_v5_run as er
from supplychainworld import eval19_v5_summary as sm
from supplychainworld import sarvam_adapter as sa

ROOT = Path(__file__).resolve().parents[1]
JSON = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=12),
                    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=8), c, max_size=4), max_leaves=12)


def run_plan(plan, state, routes, **kw):
    kw.setdefault('keys', {'sarvam': KEY})
    return er.run(plan, state, routes, sleep=lambda s: None, min_interval=0.0, out=lambda *_: None, **kw)


class MalformedInputs(unittest.TestCase):
    @settings(max_examples=150)
    @given(JSON)
    def test_a_garbage_roster_only_ever_raises_roster_error(self, obj):
        try:
            er.validate_roster(obj)
        except er.RosterError:
            pass

    @settings(max_examples=150)
    @given(JSON)
    def test_a_garbage_plan_only_ever_raises_preflight_error(self, obj):
        try:
            er.check_plan(obj)
        except er.PreflightError:
            pass

    @settings(max_examples=60, suppress_health_check=[HealthCheck.too_slow])
    @given(st.dictionaries(st.sampled_from(['schema', 'plan_sha256', 'models', 'queue', 'harness_sha256', 'fixture_sha256', 'spend']), JSON))
    def test_a_plan_with_the_right_keys_and_wrong_values_is_refused_cleanly(self, d):
        p = full_plan()
        p.update(d)
        try:
            er.check_plan(p)
        except er.PreflightError:
            pass

    def test_a_file_edited_or_removed_after_the_plan_was_made_is_refused(self):
        with tempfile.TemporaryDirectory() as root:
            for rel in list(er.HARNESS_FILES) + list(er.FIXTURE_FILES):
                dst = Path(root) / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / rel, dst)
            plan = er.build_plan(root=root, git_head='t')
            er.check_plan(plan, root)
            for rel in ('src/supplychainworld/llm_adapter_v2.py', 'src/supplychainworld/dynamic_verifier_v7.py',
                        'src/supplychainworld/tracing_v2.py', 'fixtures/dynamic/v0.7/scenarios.json', 'config/eval19_v5_roster.json'):
                victim = Path(root) / rel
                original = victim.read_text()
                victim.write_text(original + '\n')
                with self.assertRaises(er.PreflightError, msg=rel):
                    er.check_plan(plan, root)
                victim.write_text(original)
                er.check_plan(plan, root)
            victim = Path(root) / er.HARNESS_FILES[0]
            victim.unlink()
            with self.assertRaises(er.PreflightError):
                er.check_plan(plan, root)

    def test_a_plan_with_a_paid_openrouter_id_is_refused_even_with_a_matching_hash(self):
        for bad in ('openai/gpt-4o', 'google/gemma-4-31b-it', 'recursive/flint-v1.0'):
            p = full_plan()
            p['models'][1] = dict(p['models'][1], id=bad)
            p['plan_sha256'] = er.sha_plan(p)
            with self.subTest(model=bad), self.assertRaises(er.PreflightError):
                er.check_plan(p)

    def test_a_run_never_starts_on_a_plan_whose_cap_was_raised(self):
        p = full_plan()
        with tempfile.TemporaryDirectory() as d, self.assertRaises(er.PreflightError):
            er.run(p, d, mock_routes(), cap_inr=p['spend']['sarvam']['hard_cap_inr'] + 1, sleep=lambda s: None, min_interval=0.0)

    def test_a_run_for_a_model_not_in_the_plan_is_refused(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(er.PreflightError):
            er.run(full_plan(), d, mock_routes(), only_models=['openai/gpt-4o'], sleep=lambda s: None, min_interval=0.0)


def throwing(request):
    raise OSError('boom ' + KEY)


def junk_ok(request):
    return 200, {}, b'{"choices": "not a list", "usage": 7}'


def not_json(request):
    return 200, {}, b'<html>gateway</html>'


def error_in_200(request):
    return 200, {}, json.dumps({'error': {'message': 'rate limited ' + KEY, 'code': 429}}).encode()


HOSTILE = {'timeout': constant(0), 'server_error': constant(500), 'rate_limited': constant(429), 'forbidden': constant(403),
           'payment': constant(402), 'raises': throwing, 'junk_200': junk_ok, 'not_json': not_json, 'error_in_200': error_in_200}


class HostileProviders(unittest.TestCase):
    def test_every_kind_of_broken_provider_leaves_clean_records_no_crash_and_no_secret(self):
        plan = small_plan(models={'recursive/flint-v1.0:free', 'glm5.3-flash'}, fixtures={'s07-sudden-5d'}, repeats=1)
        for name, transport in HOSTILE.items():
            with self.subTest(provider=name), tempfile.TemporaryDirectory() as d:
                summary = run_plan(plan, d, {'openrouter': transport, 'sarvam': transport})
                recs = {p.name: json.loads(p.read_text()) for p in (Path(d) / 's01').glob('*.json')}
                self.assertEqual(len(recs), 2)
                for r in recs.values():
                    self.assertTrue('not_run' in r or r['grade']['status'] != 'complete', r.get('grade', {}).get('status'))
                    self.assertEqual(r.get('grade', {}).get('observation_leaks', []), [])
                self.assertLessEqual(summary['sarvam_inr_spent_total'], sa.CAP_INR)
                for p in Path(d).rglob('*'):
                    if p.is_file():
                        self.assertNotIn(KEY, p.read_text(), (name, p.name))
                table = sm.format_table(sm.summarize(d))      # a state full of failed runs still summarises, and scores nothing
                self.assertEqual(sm.summarize(d)['general']['total']['scored'], 0)
                self.assertNotIn(KEY, table)

    def test_unbillable_failures_are_charged_at_the_worst_case_not_zero(self):
        plan = small_plan(models={'glm5.3-flash'}, fixtures={'s07-sudden-5d'}, repeats=1)
        with tempfile.TemporaryDirectory() as d:
            summary = run_plan(plan, d, {'openrouter': constant(500), 'sarvam': constant(500)})
        self.assertGreater(summary['sarvam_inr_spent_total'], 0)

    def test_a_model_that_keeps_getting_429_is_stopped_with_a_time_and_its_other_episodes_are_not_run(self):
        plan = small_plan(models={'recursive/flint-v1.0:free'}, fixtures={'s07-sudden-5d', 's07-warned-delayed-10d'}, repeats=2)
        with tempfile.TemporaryDirectory() as d:
            summary = run_plan(plan, d, {'openrouter': constant(429), 'sarvam': constant(500)})
            recs = [json.loads(p.read_text()) for p in (Path(d) / 's01').glob('*.json')]
            stored = json.loads((Path(d) / er.STOPS_FILE).read_text())
        info = summary['stopped']['recursive/flint-v1.0:free']
        self.assertRegex(info['at_utc'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertIn('429', info['reason'])
        self.assertEqual(stored['recursive/flint-v1.0:free']['at_utc'], info['at_utc'])
        self.assertTrue(any('stopped' in r.get('not_run', '') for r in recs))

    @settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.lists(st.sampled_from(sorted(HOSTILE) + ['ok', 'ok', 'ok']), min_size=1, max_size=3), st.floats(0.0005, 0.05))
    def test_a_mix_of_failures_never_pushes_spend_past_a_tiny_cap(self, kinds, cap):
        plan = small_plan(models={'sarvam-105b', 'deepseekv4.1-flash-1017'}, fixtures={'s07-sudden-5d'}, repeats=1)
        seq = iter(kinds * 1000)
        good = mock_routes()['sarvam']

        def mixed(request):
            k = next(seq)
            return good(request) if k == 'ok' else HOSTILE[k](request)
        with tempfile.TemporaryDirectory() as d:
            summary = run_plan(plan, d, {'openrouter': constant(500), 'sarvam': mixed}, cap_inr=cap)
        self.assertLessEqual(summary['sarvam_inr_spent_total'], cap + 1e-9)


class DamagedState(unittest.TestCase):
    @settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.lists(JSON, max_size=6))
    def test_garbage_record_files_never_crash_the_summary(self, blobs):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 's01').mkdir()
            for i, b in enumerate(blobs):
                (Path(d) / 's01' / ('x%d.json' % i)).write_text(json.dumps(b))
            (Path(d) / 's01' / 'broken.json').write_text('{not json')
            summary = sm.summarize(d)
            sm.format_table(summary)
            self.assertEqual(summary['general']['total']['records'], len(blobs) + 1)

    def test_a_damaged_stop_file_does_not_stop_the_run_and_a_stop_without_a_time_is_never_lifted(self):
        plan = small_plan(models={'recursive/flint-v1.0:free'}, fixtures={'s07-sudden-5d'}, repeats=1)
        for content in ('{not json', '[]', '5', json.dumps({'recursive/flint-v1.0:free': 'old style reason'}),
                        json.dumps({'recursive/flint-v1.0:free': {'reason': 'x'}})):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as d:
                (Path(d) / er.STOPS_FILE).write_text(content)
                run_plan(plan, d, mock_routes(), lift_stops_after_hours=0.0)
                rec = json.loads(next((Path(d) / 's01').glob('*.json')).read_text())
                stopped = content.startswith('{"recursive')
                self.assertEqual('not_run' in rec, stopped, content)


class PrivateStrings(unittest.TestCase):
    def test_a_request_carrying_a_scenario_name_is_refused_before_it_reaches_the_provider(self):
        sent = []
        g = er.GuardV5(lambda req: sent.append(req) or (200, {}, b'{}'), sleep=lambda s: None, min_interval=0.0,
                       private_strings=[f['fixture_id'] for f in er.fixtures()])
        g.model, g.phase = 'm', 'probe'
        for name in (f['fixture_id'] for f in er.fixtures()):
            status, _, _ = g({'url': 'x', 'headers': {}, 'body': json.dumps({'note': name}).encode()})
            self.assertEqual(status, 418, name)
        for marker in ev.PRIVATE_MARKERS:
            status, _, _ = g({'url': 'x', 'headers': {}, 'body': json.dumps({'note': marker}).encode()})
            self.assertEqual(status, 418, marker)
        self.assertEqual(sent, [])


if __name__ == '__main__':
    unittest.main()
