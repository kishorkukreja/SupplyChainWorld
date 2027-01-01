"""Tests for langfuse_run_export: Langfuse is ON by default and a run can never go untraced without saying so. No network, fake client.

Traceability:
  default on; only SCW_LANGFUSE=0/off/false/no switches it off; missing keys are named, never silent ......... Property
  export_run never raises and always returns a headline, whatever the rows, logs or env hold .................. Fuzz
  a run with nothing sent says NOTHING SENT in its headline; a full send says all rows sent ................... Property
  NVIDIA rows (also through the OpenRouter route) are withheld and counted, never sent ....................... Property
  a finished run folder with real session logs is sent once per row through the real export code ............ E2E
  the report holds variable names only, never a key value ................................................... Leak
"""
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from support import tracing_fixtures as tf
from support.fuzz import json_blobs
from test_harness_langfuse import log_records, row, write_log

from supplychainworld import langfuse_run_export as hlr
from supplychainworld import tracing as t1
from supplychainworld import tracing_v3 as t3

KEYS = {'LANGFUSE_PUBLIC_KEY': 'pk-SECRETPUB', 'LANGFUSE_SECRET_KEY': 'sk-SECRETVALUE', 'LANGFUSE_BASE_URL': 'https://example.invalid'}


def make_run(root, rows, logs=True):
    run_dir, diag = Path(root) / 'runs' / 'r1', Path(root) / 'diag'
    run_dir.mkdir(parents=True)
    (run_dir / 'rows.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    diag.mkdir()
    if logs:
        for i, r in enumerate(rows):
            if r['provider'] == 'nvidia':
                continue
            recs = log_records(1, ' ep%d' % i)
            recs[0]['timestamp'] = '2026-12-31T13:01:00.000Z'
            write_log(diag / ('ep%04d-%s-%s-%s-r%s-1' % (i, hlr.slug(r['model']), r['kind'], r['fixture_id'], r['repeat'])), recs)
    return run_dir, diag


class Status(unittest.TestCase):
    def test_the_older_switch_is_untouched_and_stays_off_without_the_exact_value(self):
        self.assertIsNone(t1.tracing_client(dict(KEYS), factory=lambda **kw: 1))
        self.assertEqual(t1.tracing_client(dict(KEYS, SCW_LANGFUSE='1'), factory=lambda **kw: 'c'), 'c')
        self.assertIsNone(t3.tracing_client({}, factory=lambda **kw: 1))


    @given(st.sampled_from(['0', 'off', 'false', 'no', 'OFF', ' False ']))
    def test_only_an_explicit_off_switches_it_off(self, v):
        self.assertEqual(t3.tracing_status(dict(KEYS, SCW_LANGFUSE=v))['state'], 'off_by_switch')

    @given(st.sampled_from([None, '1', 'yes', 'on', '', 'anything']))
    def test_every_other_value_is_on(self, v):
        env = dict(KEYS) if v is None else dict(KEYS, SCW_LANGFUSE=v)
        self.assertEqual(t3.tracing_status(env)['state'], 'on')

    @given(st.sets(st.sampled_from(sorted(KEYS))))
    def test_missing_keys_are_named_and_never_silent(self, drop):
        env = {k: v for k, v in KEYS.items() if k not in drop}
        st_ = t3.tracing_status(env)
        self.assertEqual(st_['state'], 'no_keys' if drop else 'on')
        self.assertEqual(sorted(st_['missing']), sorted(drop))
        self.assertEqual(t3.tracing_client(env, factory=lambda **kw: 1) is None, bool(drop))


class Run(unittest.TestCase):
    def test_a_finished_run_is_sent_and_nvidia_is_withheld_and_counted(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(arm='bare', repeat=1), row(arm='mgr_s01', repeat=1, fixture='s07-multitier-cancel-10d'),
                    row(model='qwen/qwen4-35b-a3b', provider='nvidia')]
            run_dir, diag = make_run(d, rows)
            client = tf.FakeClient()
            rep = hlr.export_run(run_dir, diag, 'r1', env=KEYS, client=client, propagate=tf.fake_propagate)
            self.assertEqual((rep['sent'], rep['nvidia_withheld'], rep['untraced']), (2, 1, 1))
            self.assertEqual(client.flushes, 2)
            self.assertIn('NOT SENT: 1 NVIDIA withheld', rep['headline'])
            again = hlr.export_run(run_dir, diag, 'r1', env=KEYS, client=tf.FakeClient(), propagate=tf.fake_propagate)
            self.assertEqual(again['sent'], 2)                         # the same trace ids: Langfuse keeps one each

    def test_all_sent_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir, diag = make_run(d, [row()])
            rep = hlr.export_run(run_dir, diag, 'r1', env=KEYS, client=tf.FakeClient(), propagate=tf.fake_propagate)
            self.assertEqual(rep['headline'], 'LANGFUSE: all 1 rows sent')

    def test_missing_keys_switch_and_missing_logs_are_said_loudly(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir, diag = make_run(d, [row(), row(repeat=2)])
            no_keys = hlr.export_run(run_dir, diag, 'r1', env={'LANGFUSE_PUBLIC_KEY': 'p'})
            self.assertTrue(no_keys['headline'].startswith('LANGFUSE: NOTHING SENT, missing LANGFUSE_SECRET_KEY'))
            self.assertEqual(no_keys['untraced'], 2)
            off = hlr.export_run(run_dir, diag, 'r1', env=dict(KEYS, SCW_LANGFUSE='0'))
            self.assertIn('NOTHING SENT', off['headline'])
            self.assertIn('switched off', off['headline'])
            run2, diag2 = make_run(Path(d) / 'b', [row()], logs=False)
            nolog = hlr.export_run(run2, diag2, 'r1', env=KEYS, client=tf.FakeClient(), propagate=tf.fake_propagate)
            self.assertEqual((nolog['sent'], nolog['no_session_log']), (0, 1))
            self.assertIn('1 without a session log', nolog['headline'])

    def test_a_failing_client_costs_nothing_and_is_counted(self):
        class Boom(tf.FakeClient):
            def flush(self):
                raise RuntimeError('network down sk-SECRETVALUE')
        with tempfile.TemporaryDirectory() as d:
            run_dir, diag = make_run(d, [row()])
            rep = hlr.export_run(run_dir, diag, 'r1', env=KEYS, client=Boom(), propagate=tf.fake_propagate)
            self.assertEqual((rep['sent'], rep['failed']), (0, 1))
            self.assertNotIn('SECRETVALUE', json.dumps(rep))

    def test_report_after_run_prints_the_headline_and_keeps_the_report_outside_the_run_folder(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir, diag = make_run(d, [row()])
            lines = []
            rep = hlr.report_after_run(run_dir, diag, 'r1', env={}, printer=lines.append)
            self.assertTrue(lines[0].startswith('LANGFUSE: NOTHING SENT, missing'))
            self.assertTrue((diag / 'langfuse_export_r1.json').is_file())
            self.assertFalse((run_dir / 'langfuse_export_r1.json').exists())
            self.assertEqual(rep['untraced'], 1)
            self.assertNotIn('SECRETVALUE', (diag / 'langfuse_export_r1.json').read_text())


class NemotronAllowed(unittest.TestCase):
    NEM = 'nvidia/nemotron-3-ultra-550b-a55b:free'

    def test_nemotron_is_sent_and_qwen4_and_other_nvidia_models_stay_withheld(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(model=self.NEM, provider='openrouter'), row(model='qwen/qwen4-35b-a3b', provider='nvidia', fixture='s07-multitier-cancel-10d'),
                    row(model='nvidia/other-model', provider='openrouter', fixture='s07-sudden-5d', repeat=2)]
            run_dir, diag = make_run(d, rows)
            for i, r in enumerate(rows):             # give every row a log, so only the rule decides
                write_log(diag / ('ep%04d-%s-%s-%s-r%s-1' % (i, hlr.slug(r['model']), r['kind'], r['fixture_id'], r['repeat'])), log_records(1))
            client = tf.FakeClient()
            rep = hlr.export_run(run_dir, diag, 'r1', env=KEYS, client=client, propagate=tf.fake_propagate)
            self.assertEqual((rep['sent'], rep['nvidia_withheld']), (1, 2))
            self.assertEqual(client.flushes, 1)

    def test_the_allowance_is_temporary_and_exact(self):
        from supplychainworld import harness_langfuse as hl
        before = hl._is_nvidia
        with hlr._nvidia_allowance(self.NEM):
            self.assertFalse(hl._is_nvidia('openrouter', self.NEM))
            self.assertTrue(hl._is_nvidia('nvidia', 'qwen/qwen4-35b-a3b'))
        self.assertIs(hl._is_nvidia, before)
        self.assertTrue(hl._is_nvidia('openrouter', self.NEM))

    @given(st.text(max_size=40))
    def test_nothing_but_the_nemotron_prefix_is_allowed(self, m):
        self.assertEqual(hlr.nvidia_allowed(m), m.lower().startswith('nvidia/nemotron-3-ultra'))

    def test_harbor_episode_folders_are_staged_for_the_matcher(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(model=self.NEM, provider='openrouter'), row(model=self.NEM, provider='openrouter', repeat=2)]
            eps, out = Path(d) / 'eps', Path(d) / 'out'
            out.mkdir()
            recs = log_records(1)
            recs[0]['timestamp'] = '2026-12-31T13:01:00.000Z'
            write_log(eps / 'ep0001' / 'harbor' / 'jobs' / 'j' / 't' / 'agent' / 'pi_session', recs)     # ep0002 has no log
            self.assertEqual(hlr.stage_harbor_sessions(rows, eps, out), 1)
            self.assertEqual(list(hlr.match(rows, sorted(out.glob('ep*')))), [0])


class MissingPackage(unittest.TestCase):
    def test_a_missing_langfuse_package_is_a_clear_not_sent_line_and_the_dependency_is_pinned(self):
        import sys
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            run_dir, diag = make_run(d, [row()])
            with mock.patch.dict(sys.modules, {'langfuse': None}):
                rep = hlr.export_run(run_dir, diag, 'r1', env=KEYS)
        self.assertTrue(rep['headline'].startswith('LANGFUSE: NOTHING SENT'))
        self.assertIn('langfuse package is not installed', rep['headline'])
        self.assertEqual(rep['untraced'], 1)
        text = (Path(__file__).resolve().parents[1] / 'pyproject.toml').read_text()
        base = text.split('[project.optional-dependencies]')[0]
        self.assertIn('langfuse==', base)                        # in the base install, so a fresh container can send


class Wrapper(unittest.TestCase):
    def test_the_wrapper_keeps_the_scripts_exit_code_and_says_when_nothing_was_sent(self):
        import subprocess
        import sys
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            s = Path(d) / 'fake_run.py'
            s.write_text('import sys\nprint("ran", sys.argv[1:])\nsys.exit(3)\n')
            out = subprocess.run([sys.executable, str(root / 'scripts' / 'run_traced.py'), str(s), '--x', '1'], capture_output=True, text=True, timeout=60,
                                 env={'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(root / 'src')})
        self.assertEqual(out.returncode, 3)
        self.assertIn("ran ['--x', '1']", out.stdout)
        self.assertIn('LANGFUSE: NOTHING SENT', out.stdout)


class Fuzz(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(json_blobs, st.sampled_from([{}, KEYS, dict(KEYS, SCW_LANGFUSE='0')]))
    def test_garbage_rows_never_raise_and_always_give_a_headline(self, blob, env):
        with tempfile.TemporaryDirectory() as d:
            run_dir, diag = Path(d) / 'r', Path(d) / 'diag'
            run_dir.mkdir()
            (run_dir / 'rows.jsonl').write_text(json.dumps(blob) + '\n{"torn')
            rep = hlr.export_run(run_dir, diag, 'x', env=env, client=tf.FakeClient(), propagate=tf.fake_propagate)
            self.assertTrue(rep['headline'].startswith('LANGFUSE'))
        rep = hlr.export_run(Path('/nonexistent/run'), Path('/nonexistent/diag'), 'x', env=env)
        self.assertTrue(rep['headline'].startswith('LANGFUSE'))


if __name__ == '__main__':
    unittest.main()
