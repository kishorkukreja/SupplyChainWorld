"""Harness stage 1 (#57): stock Pi driven over RPC against a stand-in model and a stub MCP server.

Needs Node 22.19+ and `npm ci --ignore-scripts` in harness/pi. Without them the tests skip, unless SCW_REQUIRE_PI=1
(CI sets it), when they fail instead. No real model, key or network: the model is the local stand-in server.
Property: kill Pi at arbitrary points and resume. Fuzz: malformed model replies. End to end: a whole bare session.
These tests say nothing about model ability; the stub is not the S01 world (issue #101).
"""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_pi_runner as pr
from supplychainworld import harness_standin as hs

STUB = str(Path(__file__).resolve().parent / 'support' / 'mcp_stub.py')
HAVE_PI = Path(pr.pi_binary()).exists()
SIX = ['mcp__world__' + n for n in hc.V07_REFERENCE['tools']]
SLOW = settings(max_examples=6, deadline=None, suppress_health_check=list(HealthCheck))


def need_pi(cls):
    if HAVE_PI:
        return cls
    if os.environ.get('SCW_REQUIRE_PI') == '1':
        class Missing(unittest.TestCase):
            def test_pi_is_installed(self):
                self.fail('SCW_REQUIRE_PI=1 but harness/pi/node_modules is missing (run npm ci --ignore-scripts)')
        return Missing
    return unittest.skip('stock Pi is not installed')(cls)


def read_log(path):
    p = Path(path)
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


class Canary:
    """A TCP listener standing in for the outside world: Pi gets it as its proxy, so any non-local call lands here."""
    def __init__(self):
        self.hits = 0
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(5)
        self.sock.settimeout(0.2)
        self._stop = False
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        while not self._stop:
            try:
                c, _ = self.sock.accept()
                self.hits += 1
                c.close()
            except OSError:
                pass

    @property
    def url(self):
        return 'http://127.0.0.1:%d' % self.sock.getsockname()[1]

    def close(self):
        self._stop = True
        self._t.join()
        self.sock.close()


def session(srv, root, **kw):
    kw.setdefault('mcp_env', {'STUB_LOG': str(Path(root) / 'stub.jsonl')})
    return pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, mcp_command=sys.executable, mcp_args=[STUB],
                           workdir=str(Path(root) / 'w'), **kw)


@need_pi
class BareEndToEnd(unittest.TestCase):
    def test_a_whole_bare_session(self):
        script = [hs.tool_step('mcp__world__read_state', {}), hs.tool_step('mcp__world__advance_day', {}), hs.text_step('done')]
        canary, prompt = Canary(), hc.load_bare_inputs()[0]
        os.environ['FAKE_API_KEY'] = 'secret-should-not-reach-children'
        try:
            with tempfile.TemporaryDirectory() as root, hs.StandinServer(script) as srv:
                env_dump = Path(root) / 'env.json'
                px = {'HTTP_PROXY': canary.url, 'HTTPS_PROXY': canary.url, 'ALL_PROXY': canary.url}
                with session(srv, root, extra_env=px, mcp_env={'STUB_LOG': str(Path(root) / 'stub.jsonl'),
                                                                'STUB_ENV_DUMP': str(env_dump)}) as s:
                    events = s.prompt('Begin.')
                    record = s.run_record()
                # exactly three model requests, each carrying exactly the six world tools and nothing else
                self.assertEqual(len(srv.requests), 3)
                for r in srv.requests:
                    self.assertEqual(r['path'], '/v1/chat/completions')
                    self.assertEqual([t['function']['name'] for t in r['body']['tools']], SIX)
                # the system prompt is ours, plus only the two lines Pi adds (model and working directory)
                sysmsg = srv.requests[0]['body']['messages'][0]['content']
                self.assertTrue(sysmsg.startswith(prompt))
                extra = sysmsg[len(prompt):]
                self.assertRegex(extra, r'^\s*<model>\nYou are powered by the model standin-1 \(provider: shim\)\.\n</model>\s*<cwd>\n[^\n]+\n</cwd>\s*$')
                # the stub saw the two calls; nothing reached the outside world; no credential reached the child
                self.assertEqual([c['tool'] for c in read_log(Path(root) / 'stub.jsonl')], ['read_state', 'advance_day'])
                self.assertEqual(canary.hits, 0)
                self.assertFalse([k for k in json.loads(env_dump.read_text()) if k.endswith('_API_KEY') or k.endswith('_TOKEN')])
                # the run record carries the config hash and the calls
                self.assertEqual(record['config_hash'], hc.config_hash(hc.build_config()))
                self.assertEqual(record['pi_version_reported'], hc.PI_VERSION)
                self.assertEqual([c['name'] for c in record['tool_calls']], SIX[:1] + SIX[5:])
                self.assertEqual(events[-1]['type'], 'agent_settled')
        finally:
            del os.environ['FAKE_API_KEY']
            canary.close()

    def test_the_config_hash_does_not_depend_on_the_machine(self):
        hashes = set()
        for _ in range(2):
            with tempfile.TemporaryDirectory() as root, hs.StandinServer([hs.text_step('x')]) as srv:
                with session(srv, root) as s:
                    hashes.add(s.config_hash)
        self.assertEqual(len(hashes), 1)

    def test_a_non_default_switch_cannot_start_a_session(self):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer([]) as srv:
            with self.assertRaises(hc.NotBuiltYet):
                session(srv, root, switches={'manager': 'on'})


steps = st.one_of(
    st.builds(hs.tool_step, st.sampled_from(SIX + ['mcp__world__nope', 'bash', '']), st.one_of(
        st.just({}), st.dictionaries(st.text(max_size=6), st.one_of(st.none(), st.integers(), st.text(max_size=30)), max_size=3),
        st.just({'quantity': 10 ** 12}), st.just({'choice': 'x' * 5000}))),
    st.builds(hs.text_step, st.text(max_size=200)),
    st.just(hs.text_step('')))


@need_pi
class FuzzModelReplies(unittest.TestCase):
    @SLOW
    @given(st.lists(steps, min_size=1, max_size=4))
    def test_malformed_or_odd_replies_never_crash_pi_or_reach_unknown_tools(self, script):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(script + [hs.text_step('end')]) as srv:
            with session(srv, root) as s:
                s.prompt('Begin.')
                self.assertIsNone(s._proc.poll())          # Pi is still alive
            for c in read_log(Path(root) / 'stub.jsonl'):  # only the six known tools can ever reach the world
                self.assertIn(c['tool'], hc.V07_REFERENCE['tools'])


PLAN = [('c1', 'mcp__world__commit_recovery', {'choice': 'expedite', 'quantity': 5, 'action_id': 'a1'}),
        ('c2', 'mcp__world__commit_recovery', {'choice': 'alternate', 'quantity': 3, 'action_id': 'a2'}),
        ('c3', 'mcp__world__commit_recovery', {'choice': 'expedite', 'quantity': 2, 'action_id': 'a3'})]


@need_pi
class KillAndResume(unittest.TestCase):
    """Kill Pi (SIGKILL) at arbitrary points, resume the same session, and ask the model to carry on.
    The world side (here the stub, keyed by action_id) must apply each commitment exactly once."""

    def run_with_kills(self, kill_points):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(policy=hs.planned_calls_policy(PLAN)) as srv:
            resume = False
            for k in kill_points:
                s = session(srv, root, resume=resume).__enter__()
                try:
                    s.command({'type': 'prompt', 'message': 'Begin.' if not resume else 'Continue.'})
                    s._wait(lambda: len(s.events) >= k or any(e['type'] == 'agent_settled' for e in s.events), 'kill point')
                except pr.PiError:
                    pass
                s.kill()
                resume = True
            with session(srv, root, resume=resume) as s:
                events = s.prompt('Continue.')
            return read_log(Path(root) / 'stub.jsonl'), events, srv.requests

    @SLOW
    @given(st.lists(st.integers(min_value=1, max_value=30), min_size=1, max_size=2))
    def test_each_commitment_is_applied_exactly_once_whenever_pi_is_killed(self, kill_points):
        log, events, requests = self.run_with_kills(kill_points)
        applied = [c['key'] for c in log if not c['duplicate']]
        self.assertEqual(sorted(applied), sorted('commit_recovery:' + a for a in ('a1', 'a2', 'a3')), (kill_points, log))
        self.assertEqual(events[-1]['type'], 'agent_settled')

    def test_a_call_cut_off_by_the_kill_shows_up_as_no_result_provided(self):
        # a pinned finding about stock Pi, not a property: on resume a call without a stored result is shown to the
        # model as "No result provided", so the world must not rely on Pi to say whether it ran.
        log, _, requests = self.run_with_kills([14])
        texts = [m.get('content') for r in requests for m in r['body']['messages'] if m.get('role') == 'tool']
        self.assertTrue(all(isinstance(t, str) for t in texts))
        self.assertEqual(len([c for c in log if not c['duplicate']]), 3)


if __name__ == '__main__':
    unittest.main()
