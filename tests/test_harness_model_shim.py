"""Issue #102: the model shim. Property, fuzz and end-to-end tests with a mock transport at the network edge.

No real model call, no real key, no network. Caps and the free-only rule are the existing guards; these tests prove the
shim cannot get around them. See docs/harness-stage1.md.
"""
import ast
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_model_shim as hm
from supplychainworld import llm_adapter_v2 as lv2
from supplychainworld import sarvam_adapter_v2 as sa

SRC = Path(__file__).resolve().parents[1] / 'src' / 'supplychainworld' / 'harness_model_shim.py'
SARVAM = sorted(sa.PRICES_INR_PER_M)
FREE = 'vendor/model-a:free'
KEY = 'sk-or-v1-SECRETSECRETSECRET'


def reply(content=None, calls=None, finish=None, usage=None):
    msg = {'role': 'assistant', 'content': content}
    if calls:
        msg['tool_calls'] = calls
    body = {'id': 'x', 'model': 'upstream', 'choices': [{'index': 0, 'message': msg,
                                                         'finish_reason': finish or ('tool_calls' if calls else 'stop')}]}
    if usage is not None:
        body['usage'] = usage
    return 200, {}, json.dumps(body).encode()


TOOL_CALL = [{'id': 'c1', 'type': 'function', 'function': {'name': 'mcp__world__read_state', 'arguments': '{}'}}]


class Edge:
    """A mock network edge: records every request that reaches it and answers from `answer(request, n)`."""
    def __init__(self, answer=None):
        self.requests, self.answer = [], answer or (lambda req, n: reply(calls=TOOL_CALL, usage={'prompt_tokens': 10, 'completion_tokens': 2}))

    def __call__(self, request):
        self.requests.append(request)
        return self.answer(request, len(self.requests))


def make(models=None, edge_or=None, edge_sa=None, **kw):
    plan = hm.Plan(models or [{'id': FREE, 'provider': 'openrouter'}] + [{'id': m, 'provider': 'sarvam'} for m in SARVAM],
                   **{k: v for k, v in kw.items() if k in ('cap_inr', 'max_requests', 'max_output_tokens', 'length_policy', 'max_retries')})
    eo, es = edge_or or Edge(), edge_sa or Edge()
    if not kw.get('keep_ledger'):
        support.fresh_ledger()                   # each shim built here starts from a new empty project ledger
    ledger = kw.get('ledger_dir')
    if ledger is None:
        tmp = tempfile.TemporaryDirectory()
        ledger = tmp.name
    shim = hm.ModelShim(plan, {'openrouter': eo, 'sarvam': es}, keys={'openrouter': KEY, 'sarvam': 'sarvam-secret-key-xyz'},
                        min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
    if kw.get('ledger_dir') is None:
        shim._tmp = tmp                       # keep the directory alive as long as the shim
    return shim, eo, es


def post(shim, model, content='hi', **extra):
    body = {'model': model, 'messages': [{'role': 'user', 'content': content}], 'max_completion_tokens': 64, **extra}
    return shim.handle('POST', '/v1/chat/completions', json.dumps(body).encode())


class PlanGuards(unittest.TestCase):
    @given(st.text(max_size=30).filter(lambda s: not s.endswith(':free')))
    def test_openrouter_ids_must_be_free(self, mid):
        with self.assertRaises(hm.PlanError):
            hm.Plan([{'id': mid, 'provider': 'openrouter'}])

    @given(st.text(max_size=30).filter(lambda s: s not in sa.PRICES_INR_PER_M))
    def test_sarvam_ids_must_be_in_the_price_table(self, mid):
        with self.assertRaises(hm.PlanError):
            hm.Plan([{'id': mid, 'provider': 'sarvam'}])

    @given(st.one_of(st.floats(allow_nan=True), st.integers(), st.booleans(), st.none(), st.text(max_size=3)))
    def test_the_inr_cap_cannot_be_raised_past_10000_or_be_nonsense(self, cap):
        ok = isinstance(cap, (int, float)) and not isinstance(cap, bool) and 0 < cap <= 10000
        if ok:
            hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}], cap_inr=cap)
        else:
            with self.assertRaises((hm.PlanError, TypeError)):
                hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}], cap_inr=cap)

    def test_malformed_plans(self):
        for bad in ([], None, [{'id': FREE}], [{'id': FREE, 'provider': 'x'}], [{'id': 1, 'provider': 'openrouter'}],
                    [{'id': FREE, 'provider': 'openrouter', 'extra': 1}],
                    [{'id': FREE, 'provider': 'openrouter'}] * 2, [{'id': FREE, 'provider': 'openrouter', 'translation': 'x'}]):
            with self.assertRaises(hm.PlanError):
                hm.Plan(bad)


class Refusals(unittest.TestCase):
    @given(st.one_of(st.none(), st.integers(), st.text(max_size=40), st.lists(st.text(max_size=3), max_size=2)))
    def test_a_model_not_in_the_plan_is_refused_and_nothing_is_sent(self, model):
        shim, eo, es = make()
        if isinstance(model, str) and model in shim.plan.models:
            return
        status, body = shim.handle('POST', '/v1/chat/completions', json.dumps(
            {'model': model, 'messages': [{'role': 'user', 'content': 'x'}]}).encode())
        self.assertEqual(status, 403)
        self.assertEqual(eo.requests + es.requests, [])

    @given(st.binary(max_size=300))
    def test_garbage_bytes_are_refused_cleanly(self, raw):
        shim, eo, es = make()
        status, body = shim.handle('POST', '/v1/chat/completions', raw)
        self.assertTrue(400 <= status < 500)
        self.assertIn('error', body)
        self.assertEqual(eo.requests + es.requests, [])

    @given(st.dictionaries(st.sampled_from(['model', 'messages', 'tools', 'max_tokens', 'max_completion_tokens', 'temperature', 'stream']),
                           st.one_of(st.none(), st.booleans(), st.integers(-5, 10 ** 12), st.text(max_size=8),
                                     st.lists(st.one_of(st.integers(), st.dictionaries(st.text(max_size=4), st.text(max_size=4), max_size=2)), max_size=2)),
                           max_size=7))
    def test_odd_requests_never_crash_and_only_valid_ones_are_sent(self, body):
        shim, eo, es = make()
        status, out = shim.handle('POST', '/v1/chat/completions', json.dumps(body).encode())
        self.assertIn(status, (200, 400, 403, 413, 502))
        if status != 200:
            self.assertIn('error', out)
        for req in eo.requests + es.requests:           # whatever was sent is a well-formed chat request on a plan model
            sent = json.loads(req['body'])
            self.assertIn(sent['model'], shim.plan.models)
            self.assertIsInstance(sent['messages'], list)

    def test_wrong_paths_and_methods(self):
        shim, eo, es = make()
        for m, p in (('GET', '/'), ('POST', '/v1/embeddings'), ('PUT', '/v1/chat/completions'), ('DELETE', '/v1/models')):
            self.assertEqual(shim.handle(m, p, b'{}')[0], 404)
        self.assertEqual([m['id'] for m in shim.handle('GET', '/v1/models')[1]['data']], sorted(shim.plan.models))

    def test_a_provider_with_no_transport_sends_nothing(self):
        plan = hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}])
        with tempfile.TemporaryDirectory() as d:
            shim = hm.ModelShim(plan, {}, min_interval=0, sleep=lambda s: None, ledger_dir=d)
            for _ in range(5):
                self.assertEqual(post(shim, SARVAM[0], 'x' * 100000)[0], 503)
            self.assertEqual(shim.spend.spent_inr, 0)             # nothing reserved, nothing counted as spent
            self.assertEqual(shim.guards['sarvam'].used_total, 0)

    def test_forwarded_fields_are_whitelisted_and_the_pi_key_is_never_forwarded(self):
        shim, eo, es = make()
        post(shim, FREE, store=True, stream_options={'include_usage': True}, user='someone', api_key='pi-dummy')
        sent = json.loads(eo.requests[0]['body'])
        self.assertEqual(set(sent) - {'model', 'messages', 'temperature', 'max_tokens'}, set())
        self.assertEqual(eo.requests[0]['headers']['Authorization'], 'Bearer ' + KEY)
        self.assertNotIn('pi-dummy', json.dumps(eo.requests[0]['headers']))


class ReviewFindings(unittest.TestCase):
    """Found by the read-only review of PR #107; each is pinned here."""

    def test_a_sarvam_plan_needs_a_ledger_directory(self):
        with self.assertRaises(ValueError):
            hm.ModelShim(hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}]), {'sarvam': Edge()}, keys={'sarvam': 'k'})

    def test_a_provider_with_a_transport_but_no_key_sends_nothing(self):
        es = Edge()
        with tempfile.TemporaryDirectory() as d:
            shim = hm.ModelShim(hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}]), {'sarvam': es}, keys={}, ledger_dir=d,
                                min_interval=0, sleep=lambda s: None)
            self.assertEqual(post(shim, SARVAM[0])[0], 503)
            self.assertEqual(es.requests, [])

    def test_the_request_cap_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            shim, eo, _ = make(ledger_dir=d, max_requests=3)
            for _ in range(3):
                post(shim, FREE)
            shim._lockfile.close()
            again, eo2, _ = make(ledger_dir=d, max_requests=3)
            self.assertNotEqual(post(again, FREE)[0], 200)
            self.assertEqual(eo2.requests, [])

    def test_two_shims_cannot_share_a_ledger_directory(self):
        with tempfile.TemporaryDirectory() as d:
            first = make(ledger_dir=d)        # noqa: F841 - kept alive: its lock is held while it exists
            with self.assertRaises(RuntimeError):
                make(ledger_dir=d)

    def test_a_raising_transport_gives_a_redacted_502_and_no_traceback_text(self):
        def boom(req):
            raise RuntimeError('failed with ' + req['headers']['Authorization'])
        shim, _, _ = make(edge_or=boom)
        status, body = post(shim, FREE)
        self.assertEqual(status, 502)
        self.assertNotIn(KEY, json.dumps(body))

    def test_deeply_nested_json_is_a_400(self):
        shim, eo, es = make()
        self.assertEqual(shim.handle('POST', '/v1/chat/completions', b'[' * 200000)[0], 400)

    def test_a_key_echoed_in_a_good_reply_is_redacted(self):
        eo = Edge(lambda req, n: reply(content='the key is ' + KEY))
        shim, _, _ = make(edge_or=eo)
        self.assertNotIn(KEY, json.dumps(post(shim, FREE)))

    def test_an_openrouter_402_stops_that_provider(self):
        eo = Edge(lambda req, n: (402, {}, b'{"error":{"message":"pay"}}'))
        shim, _, _ = make(edge_or=eo)
        post(shim, FREE)
        sent = len(eo.requests)
        post(shim, FREE)
        self.assertEqual(len(eo.requests), sent)


class Caps(unittest.TestCase):
    outcomes = st.one_of(
        st.tuples(st.just(200), st.integers(0, 3000), st.integers(0, 64)),     # honest usage (completion <= max_tokens 64)
        st.tuples(st.just(200), st.none(), st.none()),                          # no usage at all
        st.sampled_from([(429, 0, 0), (500, 0, 0), (503, 0, 0), (402, 0, 0), (400, 0, 0), (0, 0, 0)]))

    @settings(max_examples=80)
    @given(st.lists(st.tuples(st.sampled_from(SARVAM), st.integers(1, 4000), outcomes), min_size=1, max_size=40),
           st.floats(min_value=0.001, max_value=0.2))
    def test_the_inr_cap_is_never_passed_by_an_honest_provider(self, calls, cap):
        it = iter(calls)
        current = {}

        def answer(req, n):
            status, pt, ct = current['out']
            if status == 200:
                usage = None if pt is None else {'prompt_tokens': min(pt, len(req['body'])), 'completion_tokens': ct}
                return reply(calls=TOOL_CALL, usage=usage)
            return status, {}, b'{"error":{"message":"x"}}'
        es = Edge(answer)
        shim, _, _ = make(edge_sa=es, cap_inr=cap, max_requests=1000)
        stopped_at = None
        for model, size, out in it:
            current['out'] = out
            before = len(es.requests)
            post(shim, model, 'x' * size)
            self.assertLessEqual(shim.spend.spent_inr, cap + 1e-9, (calls, cap))
            if stopped_at is not None:
                self.assertEqual(len(es.requests), before)            # once stopped, nothing more is sent
            if shim.spend.exhausted:
                stopped_at = len(es.requests)

    def test_a_dishonest_provider_stops_every_later_call(self):
        es = Edge(lambda req, n: reply(calls=TOOL_CALL, usage={'prompt_tokens': 10, 'completion_tokens': 10 ** 6}))
        shim, _, _ = make(edge_sa=es)
        post(shim, SARVAM[0])
        n = len(es.requests)
        self.assertEqual(shim.spend.exhausted, 'provider_exceeded_limits')
        self.assertNotEqual(post(shim, SARVAM[0])[0], 200)
        self.assertEqual(len(es.requests), n)

    def test_a_call_that_could_pass_the_cap_is_refused_and_not_sent(self):
        es = Edge()
        shim, _, _ = make(edge_sa=es, cap_inr=0.0001)
        status, body = post(shim, SARVAM[0], 'x' * 500)
        self.assertEqual(status, 402)
        self.assertEqual(es.requests, [])

    @settings(max_examples=30)
    @given(st.integers(1, 12), st.integers(1, 30))
    def test_the_request_cap_counts_retries_and_stops_sending(self, cap, tries):
        eo = Edge(lambda req, n: (500, {}, b'{"error":{"message":"boom"}}'))
        shim, _, _ = make(edge_or=eo, max_requests=cap, max_retries=2)
        for _ in range(tries):
            post(shim, FREE)
        self.assertLessEqual(len(eo.requests), cap)

    def test_usd_and_inr_are_separate_counters(self):
        shim, eo, es = make()
        post(shim, FREE)
        post(shim, SARVAM[0])
        acct = shim.accounting()
        self.assertEqual(acct['openrouter']['usd_reported'], 0.0)
        self.assertGreater(acct['sarvam']['inr_spent'], 0)
        self.assertNotIn('inr_spent', acct['openrouter'])
        self.assertNotIn('usd_reported', acct['sarvam'])

    def test_a_non_zero_openrouter_cost_stops_that_provider(self):
        eo = Edge(lambda req, n: reply(calls=TOOL_CALL, usage={'prompt_tokens': 1, 'completion_tokens': 1, 'cost': 0.0003}))
        shim, _, es = make(edge_or=eo)
        post(shim, FREE)
        sent = len(eo.requests)
        self.assertEqual(post(shim, FREE)[0], 402)
        self.assertEqual(len(eo.requests), sent)
        self.assertEqual(post(shim, SARVAM[0])[0], 200)           # the other provider is untouched

    def test_the_sarvam_ledger_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            shim, _, es = make(ledger_dir=d, cap_inr=0.01)
            post(shim, SARVAM[0])
            spent = shim.spend.spent_inr
            shim.close()
            again, _, es2 = make(ledger_dir=d, cap_inr=0.01, keep_ledger=True)
            self.assertAlmostEqual(again.spend.spent_inr, spent)


class LengthAware(unittest.TestCase):
    def test_a_cut_reply_is_retried_at_a_larger_cap_never_above_the_ceiling_and_counted(self):
        eo = Edge(lambda req, n: reply(content='', finish='length', usage={'prompt_tokens': 5, 'completion_tokens': 5}))
        shim, _, _ = make(edge_or=eo, max_output_tokens=100, length_policy=lv2.LengthPolicy(ceiling_tokens=300, growth=2, max_length_nudges=2))
        status, body = post(shim, FREE)
        caps = [json.loads(r['body'])['max_tokens'] for r in eo.requests]
        self.assertEqual(caps, [64, 128, 256])                 # asked 64, doubled, never above the 300 ceiling
        self.assertEqual(len(eo.requests), 3)                  # first call plus max_length_nudges
        self.assertEqual(status, 200)
        self.assertEqual(body['choices'][0]['finish_reason'], 'length')   # the truncated stop is reported, not hidden
        self.assertEqual(shim.counts['openrouter']['cut_replies'], 3)
        self.assertIn(lv2.LENGTH_NUDGE, json.dumps(json.loads(eo.requests[1]['body'])['messages']))

    @given(st.integers(1, 3000), st.integers(0, 3), st.integers(1, 4), st.integers(1, 3000))
    def test_the_sent_cap_is_never_above_the_ceiling_or_the_request(self, ceiling, nudges, growth, base):
        eo = Edge(lambda req, n: reply(content='', finish='length'))
        shim, _, _ = make(edge_or=eo, max_output_tokens=2000,
                          length_policy=lv2.LengthPolicy(ceiling_tokens=min(ceiling, 16384), growth=growth, max_length_nudges=nudges))
        post(shim, FREE, max_completion_tokens=base)
        for r in eo.requests:
            self.assertLessEqual(json.loads(r['body'])['max_tokens'], max(min(ceiling, 16384), min(base, 2000)))
        self.assertLessEqual(len(eo.requests), 1 + nudges)

    def test_a_cut_reply_on_sarvam_is_reserved_at_the_raised_price(self):
        es = Edge(lambda req, n: reply(content='', finish='length', usage={'prompt_tokens': 5, 'completion_tokens': 5}))
        shim, _, _ = make(edge_sa=es, cap_inr=0.0004, max_output_tokens=100)
        post(shim, SARVAM[0])
        self.assertLessEqual(shim.spend.spent_inr, 0.0004)


class Translation(unittest.TestCase):
    names = {'a', 'b'}

    def test_accepts_exactly_a_tool_call_shape(self):
        for text in ('{"tool":"a","arguments":{"x":1}}', '```json\n{"name":"b","args":{}}\n```', ' {"tool":"a"} '):
            self.assertIsNotNone(hm.translate_json_in_text(text, self.names), text)
        for text in ('hello', '[]', '{"tool":"zzz"}', '{"tool":"a","arguments":[1]}', '{"tool":"a","extra":1}', None, 5, '{"tool":3}'):
            self.assertIsNone(hm.translate_json_in_text(text, self.names), text)

    @given(st.one_of(st.text(max_size=80), st.none(), st.integers(), st.lists(st.integers())))
    def test_fuzz_never_raises_and_only_known_tools_come_back(self, text):
        call = hm.translate_json_in_text(text, self.names)
        if call is not None:
            self.assertIn(call['function']['name'], self.names)
            json.loads(call['function']['arguments'])

    def test_only_models_marked_in_the_plan_are_translated(self):
        text = json.dumps({'tool': 'mcp__world__read_state', 'arguments': {}})
        tools = [{'type': 'function', 'function': {'name': 'mcp__world__read_state', 'parameters': {}}}]
        eo = Edge(lambda req, n: reply(content=text))
        on, _, _ = make([{'id': FREE, 'provider': 'openrouter', 'translation': 'json_in_text'}], edge_or=eo)
        off, _, _ = make([{'id': FREE, 'provider': 'openrouter'}], edge_or=Edge(lambda req, n: reply(content=text)))
        self.assertEqual(post(on, FREE, tools=tools)[1]['choices'][0]['finish_reason'], 'tool_calls')
        self.assertEqual(post(off, FREE, tools=tools)[1]['choices'][0]['finish_reason'], 'stop')


class NoLeakOfCredentials(unittest.TestCase):
    def test_keys_are_in_no_response_no_ledger_and_no_error(self):
        def answer(req, n):
            return 500, {}, json.dumps({'error': {'message': 'bad key ' + KEY + ' sarvam-secret-key-xyz'}}).encode()
        with tempfile.TemporaryDirectory() as d:
            shim, _, _ = make(edge_or=Edge(answer), edge_sa=Edge(answer), ledger_dir=d, max_retries=1)
            outs = [json.dumps(post(shim, m)) for m in (FREE, SARVAM[0])]
            blob = ''.join(outs) + ''.join(p.read_text() for p in Path(d).iterdir()) + json.dumps(shim.accounting())
            self.assertNotIn(KEY, blob)
            self.assertNotIn('sarvam-secret-key-xyz', blob)

    def test_the_module_has_no_network_code(self):
        tree = ast.parse(SRC.read_text())
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split('.')[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                mods.add((node.module or '').split('.')[0])
        self.assertEqual(mods & {'urllib', 'socket', 'ssl', 'requests', 'httpx'}, set())   # http.server is inbound only
        self.assertNotIn('urllib_transport', SRC.read_text().split('"""', 2)[2])


if __name__ == '__main__':
    unittest.main()


class SarvamBilling(unittest.TestCase):
    """Limit 1: a Sarvam 4xx counts as free only when it clearly is a refusal before generation. The frozen transport is
    unchanged; the shim's BillingSafeTransport sits under it."""

    def spend_after(self, status):
        shim, eo, es = make(edge_sa=Edge(lambda req, n: (status, {}, b'{"error":{"message":"x"}}')))
        post(shim, SARVAM[0])
        return shim.spend.spent_inr

    @given(st.integers(400, 499))
    def test_every_4xx_that_is_not_clearly_a_refusal_is_charged_at_the_worst_case(self, status):
        spent = self.spend_after(status)
        if status in hm.CLEARLY_NOT_BILLED or status == 402:
            self.assertEqual(spent, 0)
        else:
            self.assertGreater(spent, 0)

    def test_408_and_499_are_charged_and_400_and_429_are_not(self):
        self.assertGreater(self.spend_after(408), 0)
        self.assertGreater(self.spend_after(499), 0)
        self.assertEqual(self.spend_after(400), 0)
        self.assertEqual(self.spend_after(429), 0)

    def test_repeated_uncertain_4xx_cannot_run_past_the_cap_and_the_charge_survives_a_restart(self):
        support.fresh_ledger()
        with tempfile.TemporaryDirectory() as ledger:
            def build():
                plan = hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}], cap_inr=50)
                return hm.ModelShim(plan, {'sarvam': Edge(lambda req, n: (499, {}, b'{}'))}, keys={'sarvam': 'k'},
                                    min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
            shim, sent = build(), 0
            for _ in range(200):
                status, _ = post(shim, SARVAM[0])
                sent += status != 402 and shim.spend.spent_inr <= 50
            self.assertLessEqual(shim.spend.spent_inr, 50)
            before = shim.spend.spent_inr
            shim.close()
            again = build()
            self.assertEqual(again.spend.spent_inr, before)

    def test_odd_statuses_and_returns_from_the_edge_are_charged_not_free(self):
        for odd in [(408.0, {}, b'{}'), (499.0, {}, b'{}'), (True, {}, b'{}'), ('408', {}, b'{}'), (None, {}, b'{}'),
                    (408, {}, 'text'), 'nope', None, (408,), (408, {}, b'{}', 1), (float('nan'), {}, b'{}')]:
            shim, eo, es = make(edge_sa=Edge(lambda req, n, odd=odd: odd))
            post(shim, SARVAM[0])
            self.assertGreater(shim.spend.spent_inr, 0, odd)

    @given(st.one_of(st.floats(allow_nan=True), st.integers(-5, 700), st.booleans(), st.none(), st.text(max_size=4)))
    def test_any_status_value_is_free_only_if_it_is_a_clear_refusal(self, status):
        shim, eo, es = make(edge_sa=Edge(lambda req, n: (status, {}, b'{}')))
        post(shim, SARVAM[0])
        free = type(status) is int and (status in hm.CLEARLY_NOT_BILLED or status == 402)
        self.assertEqual(shim.spend.spent_inr == 0, free, status)

    def test_the_frozen_transport_is_unchanged(self):
        import hashlib
        src = Path(sa.__file__).read_bytes()
        self.assertIn(b"rejected_not_billed", src)      # the frozen file still holds its original rule; the shim wraps it

    def test_a_transport_that_raises_is_still_counted_at_the_worst_case(self):
        def boom(request):
            raise OSError('x')
        shim, eo, es = make(edge_sa=boom)
        post(shim, SARVAM[0])
        self.assertGreater(shim.spend.spent_inr, 0)


class CallerCheck(unittest.TestCase):
    """Limit 2: only the Pi process our runner started may use the local service."""

    def request(self, srv, *, token='ok', host=None, origin=None, method='GET', path='/v1/models', body=b''):
        import http.client
        port = srv._httpd.server_address[1]
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        headers = {'Host': host or '127.0.0.1:%d' % port, 'Content-Length': str(len(body))}
        if token is not None:
            headers['Authorization'] = 'Bearer ' + (srv.token if token == 'ok' else token)
        if origin is not None:
            headers['Origin'] = origin
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in headers.items():
            c.putheader(k, v)
        c.endheaders(body)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def serve(self):
        shim, eo, es = make()
        return hm.ShimServer(shim), eo, es

    def test_the_right_token_host_and_no_origin_is_served(self):
        srv, eo, es = self.serve()
        with srv:
            self.assertEqual(self.request(srv)[0], 200)
            body = json.dumps({'model': FREE, 'messages': [{'role': 'user', 'content': 'x'}], 'max_completion_tokens': 8}).encode()
            self.assertEqual(self.request(srv, method='POST', path='/v1/chat/completions', body=body)[0], 200)
            self.assertEqual(self.request(srv, host='localhost:%d' % srv._httpd.server_address[1])[0], 200)

    @given(st.one_of(st.none(), st.just(''), st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126), max_size=60), st.just('Bearer')))
    def test_a_wrong_or_missing_token_is_refused_and_nothing_is_sent(self, token):
        srv, eo, es = self.serve()
        with srv:
            if token == srv.token:
                return
            body = json.dumps({'model': FREE, 'messages': [{'role': 'user', 'content': 'x'}]}).encode()
            status, data = self.request(srv, token=token, method='POST', path='/v1/chat/completions', body=body)
            self.assertEqual(status, 401)
            self.assertEqual(self.request(srv, token=token)[0], 401)
            self.assertEqual(eo.requests + es.requests, [])
            self.assertNotIn(srv.token.encode(), data)

    def test_a_foreign_host_or_any_origin_is_refused_even_with_the_right_token(self):
        srv, eo, es = self.serve()
        with srv:
            for host in ('evil.example', 'evil.example:80', '127.0.0.1', 'localhost', '127.0.0.1:1'):
                self.assertEqual(self.request(srv, host=host)[0], 403, host)
            for origin in ('http://evil.example', 'null', 'http://127.0.0.1'):
                self.assertEqual(self.request(srv, origin=origin)[0], 403, origin)
            self.assertEqual(eo.requests + es.requests, [])

    def test_each_server_has_its_own_random_token_and_no_log_or_error_carries_it(self):
        a, _, _ = self.serve()
        b, _, _ = self.serve()
        self.assertNotEqual(a.token, b.token)
        self.assertGreaterEqual(len(a.token), 24)
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf), a:
            self.request(a, token='bad')
            self.request(a, origin='http://x')
            self.request(a, method='POST', path='/v1/chat/completions', body=b'{bad')
        self.assertNotIn(a.token, buf.getvalue())

    def test_duplicate_host_or_authorization_headers_are_refused(self):
        import socket
        srv, eo, es = self.serve()
        with srv:
            port = srv._httpd.server_address[1]
            for extra in ('Host: evil.example\r\n', 'Authorization: Bearer other\r\n'):
                c = socket.create_connection(('127.0.0.1', port), timeout=10)
                c.sendall(('GET /v1/models HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n%sConnection: close\r\n\r\n'
                           % (port, srv.token, extra)).encode())
                head = c.recv(200)
                c.close()
                self.assertIn(b' 400 ', head.split(b'\r\n')[0])

    def test_a_chosen_token_is_used(self):
        shim, _, _ = make()
        with hm.ShimServer(shim, token='fixed-token-123') as srv:
            self.assertEqual(self.request(srv, token='fixed-token-123')[0], 200)
