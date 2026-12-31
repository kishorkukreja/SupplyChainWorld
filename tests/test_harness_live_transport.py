"""The live HTTP transports (issue #119 follow-up): they refuse to exist unless the launch check passes, only ever name the two provider
hosts, never follow a redirect, never leak a key, and stop when the owner's go is taken away. Everything runs against loopback stand-ins
or against a patched socket layer that records the host name asked for and then refuses: no real host is contacted, no key, no call.
"""
import ast
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from provider_standin import ProviderStandin
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_gate as gate
from supplychainworld import harness_live_transport as lt
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src' / 'supplychainworld'
KEY = 'Bearer sk-test-0123456789abcdef'
GOOD_HEADERS = {'Content-Type': 'application/json', 'Authorization': KEY}
FEW = settings(max_examples=40, deadline=None)
ALL_OK = [{'name': 'x', 'ok': True, 'detail': ''}]


MODEL = {p: next(m['id'] for m in bc.RUNNABLE_MODELS if m['provider'] == p) for p in ('sarvam', 'openrouter', 'nvidia')}


def body_for(provider='sarvam', **extra):
    return json.dumps(dict({'model': MODEL[provider], 'messages': []}, **extra)).encode()


def request(provider='sarvam', body=None, headers=None, url=None):
    return {'url': url or lt.ENDPOINTS[provider], 'headers': dict(GOOD_HEADERS if headers is None else headers),
            'body': body_for(provider) if body is None else body}


def live(gate_answer=None, **kw):
    """Build the live pair with the environment's proxies hidden, so a lookup shows the provider's own host and no proxy host."""
    still_ok = kw.pop('still_ok', None)
    with mock.patch('urllib.request.getproxies', return_value={}):
        return lt._build_live_transports(lambda: ALL_OK if gate_answer is None else gate_answer, still_ok or (lambda: True), **kw)


class Dns:
    """Replaces name resolution: records every host asked for and refuses, so no connection can start."""
    def __init__(self):
        self.hosts = []

    def __call__(self, host, *a, **k):
        self.hosts.append(host)
        raise socket.gaierror('refused by the test')

    def __enter__(self):
        self.patch = mock.patch('socket.getaddrinfo', self)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


class TheLiveBuilderIsGated(unittest.TestCase):
    def test_the_public_builder_takes_no_gate_and_no_check_argument(self):
        import inspect
        self.assertEqual(list(inspect.signature(lt.build_live_transports).parameters), ['providers', 'timeout'])
        for kw in ({'gate': lambda: ALL_OK}, {'still_ok': lambda: True}):
            with self.assertRaises(TypeError):
                lt.build_live_transports(**kw)
        with self.assertRaises(TypeError):
            lt.build_live_transports(lt.PROVIDERS, 5, lambda: ALL_OK)          # no positional way in either

    def test_in_the_current_repository_state_the_builder_refuses_and_opens_no_socket(self):
        with Dns() as dns:
            with self.assertRaises(lt.GateRefused) as cm:
                lt.build_live_transports()
        self.assertEqual(dns.hosts, [])
        self.assertIn('launch checks failed', str(cm.exception))

    def test_one_failed_check_is_enough_to_refuse(self):
        for bad in range(3):
            checks = [{'name': 'c%d' % i, 'ok': i != bad, 'detail': ''} for i in range(3)]
            with self.assertRaises(lt.GateRefused) as cm:
                lt._build_live_transports(lambda checks=checks: checks, lambda: True)
            self.assertIn('c%d' % bad, str(cm.exception))

    def test_an_unclear_gate_answer_is_a_refusal(self):
        for answer in (None, [], {}, 'ok', [{'name': 'x'}], [{'name': 'x', 'ok': 1}], [{'name': 'x', 'ok': 'yes'}], [None], [{'ok': True}],
                       [{'name': 'x', 'ok': True}, 7]):
            with self.assertRaises(lt.GateRefused, msg=repr(answer)):
                lt._build_live_transports(lambda a=answer: a, lambda: True)

    def test_a_gate_that_raises_is_a_refusal_too(self):
        def boom():
            raise RuntimeError('gate broke')
        with self.assertRaises(RuntimeError):
            lt._build_live_transports(boom, lambda: True)         # never swallowed into a pass

    def test_bad_provider_lists_are_refused_before_the_gate_runs(self):
        called = []
        for providers in ((), [], ['other'], ['sarvam', 'x'], 'sarvam', None, [None]):
            with self.assertRaises(lt.TransportRefused, msg=repr(providers)):
                lt._build_live_transports(lambda: called.append(1) or ALL_OK, lambda: True, providers=providers)
        self.assertEqual(called, [])

    def test_transports_cannot_be_made_directly(self):
        with self.assertRaises(lt.TransportRefused):
            lt.HttpTransport('sarvam', lt.ENDPOINTS['sarvam'], live=True, still_ok=lambda: True, timeout=5)
        with self.assertRaises(lt.TransportRefused):
            lt.HttpTransport('sarvam', lt.ENDPOINTS['sarvam'], live=True, still_ok=lambda: True, timeout=5, token=object())

    def test_even_with_the_private_token_a_transport_for_another_host_cannot_be_made(self):
        tok = lt._BUILD
        for kw in (dict(connect_url='https://evil.example/x', live=True, still_ok=lambda: True),
                   dict(connect_url=lt.ENDPOINTS['openrouter'], live=True, still_ok=lambda: True),      # the other provider's endpoint
                   dict(connect_url=lt.ENDPOINTS['sarvam'], live=True, still_ok=None),                    # live without the per-request check
                   dict(connect_url=lt.ENDPOINTS['sarvam'], live=False, still_ok=None),                   # a real host marked as a stand-in
                   dict(connect_url='http://evil.example/x', live=False, still_ok=None),
                   dict(connect_url='http://127.0.0.1@evil.example/x', live=False, still_ok=None),
                   dict(connect_url=lt.ENDPOINTS['sarvam'], live=1, still_ok=lambda: True)):
            with self.assertRaises(lt.TransportRefused, msg=kw):
                lt.HttpTransport('sarvam', timeout=5, token=tok, **kw)
        for bad in (0, -1, True, None, 'x', 4000, float('nan')):
            with self.assertRaises(lt.TransportRefused, msg=repr(bad)):
                lt.HttpTransport('sarvam', lt.ENDPOINTS['sarvam'], live=True, still_ok=lambda: True, timeout=bad, token=tok)
            with self.assertRaises(lt.TransportRefused, msg=repr(bad)):
                lt.HttpTransport('sarvam', lt.ENDPOINTS['sarvam'], live=True, still_ok=lambda: True, timeout=5, total_deadline=bad, token=tok)
        with self.assertRaises(lt.TransportRefused):
            lt.HttpTransport('other', lt.ENDPOINTS['sarvam'], live=True, still_ok=lambda: True, timeout=5, token=tok)

    def test_a_passing_gate_builds_transports_that_name_only_the_provider_host(self):
        ts = live(still_ok=lambda: True)
        for provider, t in ts.items():
            with Dns() as dns:
                status, _, _ = t(request(provider))
            self.assertEqual(status, 0)                             # the stand-in resolver refused: nothing was sent
            self.assertEqual(set(dns.hosts), {lt.LIVE_HOSTS[provider]})

    def test_taking_away_the_owner_go_stops_the_next_request(self):
        state = {'go': True}
        ts = live(still_ok=lambda: state['go'])
        t = ts['sarvam']
        with Dns() as dns:
            self.assertEqual(t(request())[0], 0)
            state['go'] = False
            status, _, body = t(request())
        self.assertEqual(status, 403)
        self.assertIn(b'not sent', body)
        self.assertEqual(len(dns.hosts), 1)                         # only the first request got as far as a lookup

    def test_a_check_that_cannot_be_made_is_a_refusal(self):
        def broken():
            raise OSError('disk gone')
        t = live(still_ok=broken)['sarvam']
        with Dns() as dns:
            self.assertEqual(t(request())[0], 403)
        self.assertEqual(dns.hosts, [])

    def test_a_non_true_answer_from_the_check_is_a_refusal(self):
        for answer in (False, None, 1, 'yes', [], {}):
            t = live(still_ok=lambda a=answer: a)['sarvam']
            with Dns() as dns:
                self.assertEqual(t(request())[0], 403, repr(answer))
            self.assertEqual(dns.hosts, [])


class RequestValidation(unittest.TestCase):
    def fresh(self, **kw):
        return live(still_ok=lambda: True, **kw)['sarvam']

    def refused(self, req):
        with Dns() as dns:
            status, _, body = self.fresh()(req)
        self.assertEqual(status, 403, repr(req)[:200])
        self.assertEqual(dns.hosts, [], repr(req)[:200])
        self.assertNotIn(KEY.encode(), body)

    def test_wrong_url_headers_or_body_are_refused_before_a_lookup(self):
        for bad in (request(url='https://evil.example/v2/chat/completions'), request(url=lt.ENDPOINTS['openrouter']),
                    request(url=lt.ENDPOINTS['sarvam'] + '/'), request(url=lt.ENDPOINTS['sarvam'] + '?x=1'),
                    request(url='http://api.sarvam.ai/v2/chat/completions'), request(url='https://api.sarvam.ai@evil.example/v2/chat/completions'),
                    request(body=b''), request(body='text'), request(body=b'x' * (lt.MAX_REQUEST_BYTES + 1)), request(body=b'not json'), request(body=b'[1]'), request(body=b'{}'),
                    request(body=body_for('openrouter', models=['anthropic/claude-opus-4'], route='fallback')),   # a paid fallback behind a free model
                    request(body=json.dumps({'model': MODEL['sarvam'], 'messages': [], 'provider': {'order': ['x']}}).encode()), request(body=body_for('sarvam', stream=True)),
                    request(body=('{"model": "openai/gpt-4o", "model": "%s", "messages": []}' % MODEL['sarvam']).encode()),   # a key named twice
                    request(body=('{"model": "%s", "messages": [], "messages": []}' % MODEL['sarvam']).encode()),
                    request(body=b'{"model": 5}'), request(body=body_for('sarvam').replace(MODEL['sarvam'].encode(), b'sarvam-405b-unlisted')),
                    request(body=body_for('openrouter')),                      # an OpenRouter model sent to the Sarvam transport
                    request(body=b'[' * 100000),                               # deep nesting must not crash the check
                    request(headers={}), request(headers={'Content-Type': 'application/json'}), request(headers={'Authorization': KEY}),
                    request(headers={**GOOD_HEADERS, 'X-Extra': '1'}), request(headers={**GOOD_HEADERS, 'Host': 'evil.example'}),
                    request(headers={**GOOD_HEADERS, 'Authorization': 'Basic abcdefghijkl'}),
                    request(headers={**GOOD_HEADERS, 'Authorization': 'Bearer x'}),
                    request(headers={**GOOD_HEADERS, 'Authorization': KEY + '\r\nX-Evil: 1'}),
                    request(headers={**GOOD_HEADERS, 'Content-Type': 'text/plain\n'}), request(headers={**GOOD_HEADERS, 'Authorization': 5}),
                    {}, {'url': lt.ENDPOINTS['sarvam']}, None, 'x', [], request(headers=None) | {'headers': 'h'}):
            self.refused(bad)

    @FEW
    @given(url=st.text(max_size=60), body=st.one_of(st.none(), st.binary(max_size=40), st.text(max_size=10)),
           headers=st.dictionaries(st.text(max_size=12), st.text(max_size=30), max_size=4))
    def test_no_random_request_ever_reaches_a_lookup_unless_it_is_exactly_valid(self, url, body, headers):
        req = {'url': url, 'headers': headers, 'body': body}
        with Dns() as dns:
            status, _, _ = self.fresh()(req)
        self.assertEqual(dns.hosts, [])
        self.assertEqual(status, 403)

    @FEW
    @given(note=st.text(max_size=60), tail=st.text(alphabet='abcdef0123456789', min_size=8, max_size=30))
    def test_an_exactly_valid_request_is_the_only_kind_that_gets_as_far_as_a_lookup(self, note, tail):
        req = request(body=body_for('sarvam', messages=[{'role': 'user', 'content': note}]), headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tail})
        with Dns() as dns:
            status, _, _ = self.fresh()(req)
        self.assertEqual(dns.hosts, ['api.sarvam.ai'])
        self.assertEqual(status, 0)

    def test_a_network_error_answers_zero_with_the_class_only(self):
        t = self.fresh()
        with Dns():
            status, _, body = t(request())
        self.assertEqual(status, 0)
        msg = json.loads(body)['error']['message']
        self.assertEqual(msg, 'URLError')
        self.assertNotIn('sk-test', body.decode())


class StandinTransports(unittest.TestCase):
    def test_only_plain_http_on_loopback_is_accepted(self):
        for url in ('http://127.0.0.1:1/x', 'http://localhost:2/x', 'http://[::1]:3/x'):
            lt.build_standin_transports({'sarvam': url})
        for url in ('https://127.0.0.1/x', 'http://api.sarvam.ai/x', 'http://127.0.0.1.evil.example/x', 'http://evil.example/x', 'http://10.0.0.1/x',
                    'http://user:pw@127.0.0.1/x', 'http://0.0.0.0/x', 'http://127.0.0.2/x', 'ftp://127.0.0.1/x', 'file:///etc/passwd', '', None, 5,
                    'http://localhost.evil.example/x', 'http://127.0.0.1@evil.example/x'):
            with self.assertRaises(lt.TransportRefused, msg=repr(url)):
                lt.build_standin_transports({'sarvam': url})
        for bad in ({}, None, {'other': 'http://127.0.0.1/x'}, [], 'x'):
            with self.assertRaises(lt.TransportRefused, msg=repr(bad)):
                lt.build_standin_transports(bad)

    def test_a_stand_in_transport_sends_exactly_the_two_headers_and_the_body(self):
        with ProviderStandin() as srv:
            t = lt.build_standin_transports({'sarvam': srv.url})['sarvam']
            sent_body = body_for('sarvam', temperature=0.2)
            status, headers, raw = t(request(body=sent_body))
        self.assertEqual((status, raw), (200, b'{"ok": true}'))
        self.assertEqual(len(srv.seen), 1)
        seen = srv.seen[0]
        self.assertEqual(seen['body'], sent_body)
        names = {k.lower() for k in seen['headers']}
        self.assertEqual(names - {'host', 'accept-encoding', 'connection', 'user-agent', 'content-length'}, {'content-type', 'authorization'})
        self.assertEqual(seen['headers']['Authorization'], KEY)
        self.assertNotIn('authorization', {k.lower() for k in headers})

    def test_a_redirect_is_not_followed_and_the_key_never_goes_to_the_other_server(self):
        with ProviderStandin() as target, ProviderStandin(mode='redirect', redirect_to=target.url) as srv:
            t = lt.build_standin_transports({'sarvam': srv.url})['sarvam']
            status, _, _ = t(request())
        self.assertEqual(status, 302)
        self.assertEqual(target.seen, [])

    def test_an_oversize_answer_is_cut_to_an_error(self):
        with ProviderStandin(mode='oversize', oversize=lt.MAX_RESPONSE_BYTES + 10) as srv:
            t = lt.build_standin_transports({'sarvam': srv.url})['sarvam']
            status, _, body = t(request())
        self.assertEqual(status, 502)
        self.assertLess(len(body), 200)

    def test_a_slow_server_times_out_with_the_class_only(self):
        with ProviderStandin(mode='hang') as srv:
            t = lt.build_standin_transports({'sarvam': srv.url}, timeout=0.5)['sarvam']
            status, _, body = t(request())
        self.assertEqual(status, 0)
        self.assertNotIn('sk-test', body.decode())

    def test_a_host_that_trickles_bytes_is_cut_at_the_total_deadline(self):
        import time as _t
        def trickle(self_):
            pass
        with ProviderStandin(mode='trickle') as srv:
            t = lt.build_standin_transports({'sarvam': srv.url}, timeout=5)['sarvam']
            t.total_deadline = 1.0                                  # the stand-in sends one byte every 0.2 seconds with a long declared length
            started = _t.monotonic()
            status, _, body = t(request())
            took = _t.monotonic() - started
        self.assertEqual(status, 0)
        self.assertIn(b'DeadlineExceeded', body)
        self.assertLess(took, 3.5)

    def test_a_refused_connection_answers_zero(self):
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
        s.close()
        t = lt.build_standin_transports({'sarvam': 'http://127.0.0.1:%d/x' % port})['sarvam']
        self.assertEqual(t(request())[0], 0)

    def test_error_statuses_and_only_the_kept_headers_pass_through(self):
        with ProviderStandin(lambda r: (429, {'Retry-After': '7', 'Set-Cookie': 'a=b', 'X-Secret': 'z'}, b'{"error": "slow"}')) as srv:
            t = lt.build_standin_transports({'sarvam': srv.url})['sarvam']
            status, headers, raw = t(request())
        self.assertEqual(status, 429)
        self.assertEqual({k.lower() for k in headers}, {'retry-after'})
        self.assertEqual(raw, b'{"error": "slow"}')

    def test_counters_say_what_was_sent_and_what_was_refused(self):
        with ProviderStandin() as srv:
            t = lt.build_standin_transports({'sarvam': srv.url})['sarvam']
            t(request())
            t(request(url='https://evil.example/x'))
            t(request(body=b''))
        self.assertEqual(t.stats(), {'provider': 'sarvam', 'live': False, 'calls': 3, 'refused': 2, 'sent': 1})
        self.assertEqual(len(srv.seen), 1)


class NothingElseOpensAConnection(unittest.TestCase):
    NETWORK = {'urllib.request', 'urllib', 'http.client', 'http', 'socket', 'requests', 'httpx', 'ssl', 'aiohttp'}

    def test_no_other_harness_module_imports_a_network_library(self):
        for path in sorted(SRC.glob('harness_*.py')):
            if path.name == 'harness_live_transport.py':
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                mods = {a.name for a in node.names} if isinstance(node, ast.Import) else {node.module or ''} if isinstance(node, ast.ImportFrom) else set()
                for m in mods:
                    if path.name in ('harness_model_shim.py',) and m in ('http.server', 'socketserver', 'http', 'socket', 'threading'):
                        continue                                    # the shim's own LOCAL listener, not a client
                    self.assertNotIn(m, {'urllib.request', 'http.client', 'requests', 'httpx', 'aiohttp', 'urllib3', 'ftplib', 'smtplib', 'telnetlib'}, (path.name, m))

    def test_the_test_seams_and_the_class_are_used_nowhere_but_the_module_and_tests(self):
        """`_build_live_transports` (the gate and check seams) and `HttpTransport` itself are reached only inside the module; the public
        builder is called with no argument but `providers` and `timeout`."""
        for path in sorted(list(SRC.glob('*.py')) + list((ROOT / 'scripts').glob('*.py'))):
            if path.name == 'harness_live_transport.py':
                continue
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    f = node.func
                    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
                    self.assertNotIn(name, ('_build_live_transports', 'HttpTransport'), path.name)
                    if name == 'build_live_transports':
                        self.assertEqual([k.arg for k in node.keywords if k.arg not in ('providers', 'timeout')], [], path.name)
                        self.assertLessEqual(len(node.args), 0, path.name)
                if isinstance(node, (ast.Name, ast.Attribute)):
                    ident = node.id if isinstance(node, ast.Name) else node.attr
                    self.assertNotEqual(ident, '_BUILD', path.name)

    def test_the_live_hosts_and_endpoints_are_fixed_constants(self):
        self.assertEqual(lt.LIVE_HOSTS, {'openrouter': 'openrouter.ai', 'sarvam': 'api.sarvam.ai', 'nvidia': 'integrate.api.nvidia.com'})
        from supplychainworld import llm_adapter, sarvam_adapter
        self.assertEqual(lt.ENDPOINTS['openrouter'], llm_adapter.ENDPOINT)
        self.assertEqual(lt.ENDPOINTS['sarvam'], sarvam_adapter.ENDPOINT)
        for e in lt.ENDPOINTS.values():
            self.assertTrue(e.startswith('https://'))


@need_pi
class EndToEndThroughTheShim(unittest.TestCase):
    """Real Pi, the real shim and ledger machinery, the real world, an HTTP stand-in behind the transport."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tests' / 'support'))
        sys.path.insert(0, str(ROOT / 'scripts'))
        import bare_dry_run
        import harness_bare_episode
        cls.dry, cls.ep = bare_dry_run, harness_bare_episode

    def run_one(self, provider, model, mode='normal'):
        fixture = self.ep.w.fixture_by_id('s07-sudden-5d')
        calls = self.dry.scripted_calls(fixture)
        support.fresh_ledger(160.43)
        from supplychainworld import harness_sarvam_total as sat
        budget = bc.RunBudget(200.0, sat.status()['spent_inr']) if provider == 'sarvam' else None
        edge = self.dry.scripted_edge(calls)
        with ProviderStandin(edge, mode=mode) as srv, tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
            transports = lt.build_standin_transports({provider: srv.url})
            res = self.ep.run_episode('s07-sudden-5d', model, provider, transports=transports, keys={provider: 'mock-key-held-by-python'},
                                      workdir=root, ledger_dir=ledger, budget=budget,
                                      allowance_inr=None if budget else 1.0)
        return res, srv, transports[provider]

    def test_a_whole_sarvam_episode_runs_through_http_and_the_key_stays_in_the_shim(self):
        res, srv, t = self.run_one('sarvam', 'sarvam-105b')
        g = res['grade']
        self.assertTrue(g['completed'] and g['verifier_feasible'] and g['replay_reproduced'])
        self.assertEqual(g['observation_leaks'], [])
        self.assertGreater(len(srv.seen), 3)
        self.assertEqual(t.stats()['sent'], len(srv.seen))
        self.assertEqual(t.stats()['refused'], 0)
        for s in srv.seen:
            self.assertEqual(s['headers']['Authorization'], 'Bearer mock-key-held-by-python')
        self.assertNotIn('mock-key-held-by-python', json.dumps(res))
        self.assertGreater(res['inr_this_episode'], 0)              # the shim counted the spend through its own guard

    def test_a_whole_openrouter_episode_runs_the_same_way(self):
        res, srv, t = self.run_one('openrouter', bc.MODELS[3]['id'])
        self.assertEqual(bc.MODELS[3]['provider'], 'openrouter')
        self.assertTrue(res['grade']['completed'])
        self.assertEqual(t.stats()['refused'], 0)
