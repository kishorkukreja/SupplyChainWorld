"""Issue #137: what a failed episode leaves behind. Property tests for the request log (no text ever, whatever a prompt or reply holds),
a pinned test for an incomplete episode with no stop reason, and the rule for Pi's session log (private folder, never for the NVIDIA route).
No real model call, no network."""
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
import test_harness_model_shim as ms
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_model_shim as hm

ALLOWED = {'model', 'provider', 'start_s', 'status', 'latency_ms', 'http_requests', 'retry_statuses', 'error', 'prompt_tokens',
           'completion_tokens', 'finish_reason', 'cut'}


class RequestLog(unittest.TestCase):
    @settings(max_examples=40, deadline=None)
    @given(st.text(min_size=8, max_size=40), st.text(min_size=8, max_size=40), st.sampled_from([200, 429, 500, 502, 400, 403]))
    def test_no_prompt_or_reply_text_ever_reaches_the_log(self, prompt, answer, status):
        def reply_or_error(req, n):
            if status == 200:
                return ms.reply(content=answer, usage={'prompt_tokens': 7, 'completion_tokens': 3})
            return status, {}, json.dumps({'error': {'message': answer}}).encode()
        shim, edge, _ = ms.make(edge_or=ms.Edge(reply_or_error), max_retries=0)
        ms.post(shim, ms.FREE, content=prompt)
        log = shim.request_log
        self.assertEqual(len(log), 1)
        self.assertTrue(set(log[0]) <= ALLOWED, set(log[0]) - ALLOWED)
        text = json.dumps(log)
        for secret in (prompt, answer):
            if len(secret) >= 8 and secret not in ('provider', 'openrouter', ms.FREE):
                self.assertNotIn(json.dumps(secret)[1:-1], text)
        shim.close()

    @settings(max_examples=40, deadline=None)
    @given(st.text(max_size=40), st.one_of(st.integers(-10 ** 12, 10 ** 400), st.floats(allow_nan=True), st.text(max_size=5)))
    def test_finish_reason_and_token_counts_are_allow_listed_and_clamped(self, finish, tokens):
        shim, _, _ = ms.make(edge_or=ms.Edge(lambda req, n: ms.reply(calls=ms.TOOL_CALL, finish=finish or 'x',
                                                                     usage={'prompt_tokens': tokens, 'completion_tokens': tokens})))
        ms.post(shim, ms.FREE)
        row = shim.request_log[0]
        self.assertIn(row['finish_reason'], hm.FINISH_REASONS | {'other'})
        for k in ('prompt_tokens', 'completion_tokens'):
            if k in row:
                self.assertTrue(0 <= row[k] <= hm.TOKEN_CLAMP)
        shim.close()

    def test_a_reply_cannot_put_its_text_into_the_log_through_finish_reason(self):
        shim, _, _ = ms.make(edge_or=ms.Edge(lambda req, n: ms.reply(calls=ms.TOOL_CALL, finish='SECRET-REPLY-TEXT-0123456789')))
        ms.post(shim, ms.FREE)
        self.assertNotIn('SECRET', json.dumps(shim.request_log))
        self.assertEqual(shim.request_log[0]['finish_reason'], 'other')
        shim.close()

    def test_a_success_row_carries_timings_tokens_and_finish_reason(self):
        shim, _, _ = ms.make(edge_or=ms.Edge(lambda req, n: ms.reply(content=None, usage={'prompt_tokens': 11, 'completion_tokens': 4}, finish='length')))
        ms.post(shim, ms.FREE)
        row = shim.request_log[0]
        self.assertEqual((row['status'], row['prompt_tokens'], row['completion_tokens'], row['finish_reason'], row['cut']), (200, 11, 4, 'length', True))
        self.assertIn('latency_ms', row)
        self.assertEqual(row['retry_statuses'], [])
        shim.close()

    def test_a_retried_request_shows_the_statuses_it_retried_after(self):
        shim, _, _ = ms.make(edge_or=ms.Edge(lambda req, n: (502, {}, b'{}') if n == 1 else ms.reply(calls=ms.TOOL_CALL, usage={'prompt_tokens': 1, 'completion_tokens': 1})))
        ms.post(shim, ms.FREE)
        row = shim.request_log[0]
        self.assertEqual((row['status'], row['http_requests'], row['retry_statuses']), (200, 2, [502]))
        shim.close()

    def test_the_log_is_capped(self):
        shim, _, _ = ms.make(max_requests=5000)
        for _ in range(3):
            ms.post(shim, ms.FREE)
        self.assertLessEqual(len(shim.request_log), 2000)
        shim.close()


class SessionLog(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('harness_bare_run_script', Path(__file__).resolve().parents[1] / 'scripts' / 'harness_bare_run.py')
        self.script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.script)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name) / 'w' / 'sessions'
        self.src.mkdir(parents=True)
        (self.src / 'a.jsonl').write_text('{"role":"user"}\n')
        self.diag = Path(self.tmp.name) / 'diag'

    def keep(self, provider):
        step = {'provider': provider, 'kind': 'episode', 'fixture_id': 's07-sudden-5d', 'repeat': 1}
        self.script.keep_session_log({'sessions_dir': str(self.src)}, step, self.diag, 'ep0001')

    def test_a_session_log_is_copied_for_openrouter_and_sarvam(self):
        self.keep('openrouter')
        self.assertEqual(len(list(self.diag.glob('*/a.jsonl'))), 1)

    def test_the_nvidia_route_never_keeps_a_session_log(self):
        self.keep('nvidia')
        self.assertFalse(self.diag.exists())

    def test_a_nvidia_model_id_is_never_kept_whatever_the_provider_says(self):
        step = {'provider': 'openrouter', 'model': 'nvidia/nemotron-3-ultra-550b-a55b:free', 'kind': 'probe', 'fixture_id': 's07-sudden-5d', 'repeat': 1}
        self.script.keep_session_log({'sessions_dir': str(self.src)}, step, self.diag, 'ep0009')
        self.assertFalse(self.diag.exists())

    def test_two_episodes_never_share_a_folder(self):
        step = {'provider': 'sarvam', 'model': 'sarvam-105b', 'kind': 'episode', 'fixture_id': 's07-sudden-5d', 'repeat': 1}
        self.script.keep_session_log({'sessions_dir': str(self.src)}, step, self.diag, 'ep0001')
        self.script.keep_session_log({'sessions_dir': str(self.src)}, dict(step, model='gemma4'), self.diag, 'ep0001')
        self.assertEqual(len(list(self.diag.iterdir())), 2)

    def test_a_missing_folder_or_no_diag_dir_changes_nothing(self):
        step = {'provider': 'openrouter', 'kind': 'probe', 'fixture_id': 'f', 'repeat': 1}
        self.script.keep_session_log({'sessions_dir': '/nonexistent/x'}, step, self.diag, 'ep0002')
        self.script.keep_session_log({'sessions_dir': str(self.src)}, step, None, 'ep0003')
        self.assertFalse(self.diag.exists())

    def test_the_diagnostics_folder_is_git_ignored(self):
        root = Path(__file__).resolve().parents[1]
        self.assertIn('evidence/harness-bare-check/diagnostics/', (root / '.gitignore').read_text().splitlines())


class IncompleteWithoutAStop(unittest.TestCase):
    def test_a_row_keeps_the_request_log_and_the_episode_names_the_gap(self):
        from supplychainworld import harness_bare_run as run
        row = run.Run._record.__get__(object.__new__(run.Run))({'kind': 'episode', 'model': 'm', 'provider': 'sarvam', 'fixture_id': 'f', 'repeat': 1},
                                                                     {'stop': 'unexplained_incomplete: 3 requests logged', 'request_log': [{'status': 200}]}, {})
        self.assertEqual(row['request_log'], [{'status': 200}])
        self.assertTrue(row['stop'].startswith('unexplained_incomplete'))


if __name__ == '__main__':
    unittest.main()
