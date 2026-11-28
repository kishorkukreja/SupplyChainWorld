"""Tests for the length-aware adapter `llm_adapter_v2` (G1). No network, no key, mocked transports only.

Order of evidence (CLAUDE.md): property tests, fuzz tests, end-to-end through the real runner, then pinned examples.
Traceability for G1:
  cut reply gets its own nudge that says it was cut and asks for a short single tool call ... E2E.test_a_cut_reply_gets_the_length_nudge
  cap raised for the retry, never above the ceiling .......... PropertyCap, PropertyAgent.test_every_request_cap_is_between_base_and_ceiling
  separate nudge budget, count bounded ....................... PropertyAgent.test_calls_per_decision_are_bounded
  `truncated` is its own stop reason ......................... E2E.test_three_cuts_in_a_row_stop_as_truncated_not_no_tool_call
  Sarvam reservation covers the raised cap, never over INR cap  PropertySpend, E2E.test_sarvam_route
  OpenRouter ids refused unless ':free' ...................... PropertyRoute
  odd finish_reason, empty or None content, huge usage ....... FuzzReplies
"""
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
import test_eval19_v2 as t2
from supplychainworld import eval19_v3 as ev3
from supplychainworld import llm_adapter as la
from supplychainworld import llm_adapter_v2 as v2
from supplychainworld import sarvam_adapter as sa
from supplychainworld.agent_runner_v6 import ObservableRunnerV6
from supplychainworld.dynamic_demo_v6 import factory, load_fixtures

FIXTURES = {f['fixture_id']: f for f in load_fixtures()}
FX = FIXTURES['s06-sudden-5d']
MODEL = t2.MODEL
SARVAM_MODEL = 'sarvam-105b'


def tool_reply(tool='advance_day', args=None):
    return t2._reply(tool, args or {})


def cut_reply(max_tokens, content='', finish='length'):
    body = {'choices': [{'message': {'role': 'assistant', 'content': content}, 'finish_reason': finish}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': max_tokens, 'total_tokens': 100 + max_tokens}}
    return 200, {}, json.dumps(body).encode()


def prose_reply(text='I think we should wait.'):
    body = {'choices': [{'message': {'role': 'assistant', 'content': text}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 8, 'total_tokens': 108}}
    return 200, {}, json.dumps(body).encode()


class Scripted:
    """Mock transport: plays 'cut' | 'prose' | 'tool' in order, then advance_day. Records every request body."""

    def __init__(self, script):
        self.script, self.bodies = list(script), []

    def __call__(self, request):
        body = json.loads(request['body'].decode())
        self.bodies.append(body)
        kind = self.script.pop(0) if self.script else 'tool'
        if kind == 'cut':
            return cut_reply(body['max_tokens'])
        if kind == 'prose':
            return prose_reply()
        return tool_reply()


class CutFirst:
    """Mock model: the first `n` requests are cut at their own max_tokens, the rest play a scripted policy."""

    def __init__(self, n, policy='combo_on_alert'):
        self.n, self.inner, self.bodies = n, t2.PolicyModel(policy), []

    def __call__(self, request):
        body = json.loads(request['body'].decode())
        self.bodies.append(body)
        if len(self.bodies) <= self.n:
            return cut_reply(body['max_tokens'])
        return self.inner(request)


def config(max_output_tokens=4096, **kw):
    return la.AdapterConfig(MODEL, max_output_tokens=max_output_tokens, max_model_calls=60, **kw)


def new_agent(transport, cfg=None, policy=None, cls=v2.LengthAwareAgent):
    runner = ObservableRunnerV6(factory(FX)())
    runner._world.reset()
    agent = cls(cfg or config(), runner.tool_definitions(), transport=transport, api_key='k', sleep=lambda s: None,
                length_policy=policy)
    return agent, runner


POLICY = st.builds(v2.LengthPolicy, ceiling_tokens=st.integers(1, v2.HARD_CEILING_TOKENS), growth=st.integers(1, v2.MAX_GROWTH),
                   max_length_nudges=st.integers(0, v2.MAX_LENGTH_NUDGES))


class PropertyCap(unittest.TestCase):
    @given(POLICY, st.integers(1, 40000), st.integers(0, 200))
    def test_the_cap_is_never_below_the_base_and_never_above_the_ceiling_unless_the_base_already_is(self, policy, base, cuts):
        cap = policy.cap_for(base, cuts)
        self.assertGreaterEqual(cap, base)
        self.assertLessEqual(cap, max(base, policy.ceiling_tokens))
        if policy.ceiling_tokens > base:
            self.assertLessEqual(cap, policy.ceiling_tokens)
            self.assertLessEqual(cap, v2.HARD_CEILING_TOKENS)

    @given(POLICY, st.integers(1, 40000), st.integers(0, 100))
    def test_the_cap_never_decreases_as_cuts_pile_up_and_the_first_call_uses_the_base(self, policy, base, cuts):
        self.assertEqual(policy.cap_for(base, 0), base)
        self.assertGreaterEqual(policy.cap_for(base, cuts + 1), policy.cap_for(base, cuts))

    @given(st.one_of(st.integers(max_value=0), st.integers(min_value=v2.HARD_CEILING_TOKENS + 1), st.floats(), st.text(), st.none(), st.booleans()))
    def test_a_ceiling_outside_the_hard_limit_is_refused(self, value):
        with self.assertRaises(ValueError):
            v2.LengthPolicy(ceiling_tokens=value)

    @given(st.one_of(st.integers(max_value=0), st.integers(min_value=v2.MAX_GROWTH + 1), st.floats(), st.none(), st.booleans()))
    def test_a_bad_growth_is_refused(self, value):
        with self.assertRaises(ValueError):
            v2.LengthPolicy(growth=value)

    @given(st.one_of(st.integers(max_value=-1), st.integers(min_value=v2.MAX_LENGTH_NUDGES + 1), st.floats(), st.none(), st.booleans()))
    def test_a_bad_length_nudge_budget_is_refused(self, value):
        with self.assertRaises(ValueError):
            v2.LengthPolicy(max_length_nudges=value)

    @given(st.one_of(st.integers(max_value=0), st.floats(), st.none(), st.booleans(), st.text()))
    def test_cap_for_refuses_a_bad_base(self, base):
        with self.assertRaises(ValueError):
            v2.LengthPolicy().cap_for(base, 0)


class PropertyAgent(unittest.TestCase):
    KINDS = st.lists(st.sampled_from(['cut', 'prose', 'tool']), max_size=14)

    @settings(max_examples=120)
    @given(KINDS, POLICY, st.integers(0, 3), st.integers(1, 9000))
    def test_calls_per_decision_are_bounded_and_every_request_cap_is_between_base_and_ceiling(self, script, policy, max_nudges, base):
        transport = Scripted(script)
        agent, runner = new_agent(transport, config(max_output_tokens=base, max_nudges=max_nudges), policy)
        decisions = 0
        for _ in range(6):
            before = len(transport.bodies)
            call = agent(runner.view())
            used = len(transport.bodies) - before
            self.assertLessEqual(used, policy.worst_case_calls_per_decision(max_nudges))
            if call is None:
                break
            decisions += 1
            runner.attempt(call)
        for body in transport.bodies:
            self.assertGreaterEqual(body['max_tokens'], base)
            self.assertLessEqual(body['max_tokens'], max(base, policy.ceiling_tokens))
        self.assertLessEqual(len(agent.calls), agent.config.max_model_calls)

    @given(st.integers(0, 3), st.integers(0, 3))
    def test_the_two_nudge_budgets_are_separate(self, length_budget, plain_budget):
        policy = v2.LengthPolicy(max_length_nudges=length_budget)
        # plain prose replies use up only max_nudges; cut replies are still allowed afterwards
        transport = Scripted(['prose'] * plain_budget + ['cut'] * length_budget + ['tool'])
        agent, runner = new_agent(transport, config(max_nudges=plain_budget), policy)
        call = agent(runner.view())
        self.assertIsNotNone(call)
        self.assertEqual(call['tool'], 'advance_day')
        self.assertEqual(len(transport.bodies), plain_budget + length_budget + 1)

    @given(st.integers(0, 3))
    def test_one_cut_too_many_stops_as_truncated(self, length_budget):
        transport = Scripted(['cut'] * (length_budget + 1))
        agent, runner = new_agent(transport, policy=v2.LengthPolicy(max_length_nudges=length_budget))
        self.assertIsNone(agent(runner.view()))
        self.assertEqual(agent.stop_reason, 'truncated')
        self.assertEqual(agent.failure['error_class'], 'truncated')
        self.assertEqual(len(transport.bodies), length_budget + 1)

    @given(st.integers(0, 3), st.integers(1, 5))
    def test_a_tool_call_resets_the_cut_streak_so_the_cap_goes_back_to_base(self, cuts, later):
        policy = v2.LengthPolicy(max_length_nudges=3)
        transport = Scripted(['cut'] * cuts + ['tool'] + ['cut'] * min(later, 3) + ['tool'])
        agent, runner = new_agent(transport, policy=policy)
        runner.attempt(agent(runner.view()))
        n = len(transport.bodies)
        runner.attempt(agent(runner.view()))
        self.assertEqual(transport.bodies[n]['max_tokens'], 4096)


class PropertyRoute(unittest.TestCase):
    @given(st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=40))
    def test_an_openrouter_id_without_free_never_reaches_an_agent(self, mid):
        if mid.endswith(':free'):
            mid = mid[:-5] + 'x'
        with self.assertRaises(la.ModelNotAllowedError):
            la.AdapterConfig(mid)                      # the frozen guard still refuses it first
        cfg = config()
        cfg.model = mid                                # even a tampered config is refused by the new agent
        runner = ObservableRunnerV6(factory(FX)())
        with self.assertRaises(la.ModelNotAllowedError):
            v2.LengthAwareAgent(cfg, runner.tool_definitions(), transport=Scripted([]), api_key='k')

    @given(st.text(min_size=1, max_size=30))
    def test_a_sarvam_id_outside_the_price_table_is_refused(self, mid):
        if mid in sa.PRICES_INR_PER_M:
            mid += '-x'
        with self.assertRaises(la.ModelNotAllowedError):
            sa.SarvamConfig(mid)
        cfg = sa.SarvamConfig(SARVAM_MODEL)
        cfg.model = mid
        runner = ObservableRunnerV6(factory(FX)())
        with self.assertRaises(la.ModelNotAllowedError):
            v2.LengthAwareAgent(cfg, runner.tool_definitions(), transport=Scripted([]), api_key='k')

    def test_a_non_config_is_refused(self):
        runner = ObservableRunnerV6(factory(FX)())
        with self.assertRaises(la.ModelNotAllowedError):
            v2.LengthAwareAgent(object(), runner.tool_definitions())

    def test_both_allowed_routes_are_accepted(self):
        runner = ObservableRunnerV6(factory(FX)())
        self.assertEqual(v2.LengthAwareAgent(config(), runner.tool_definitions(), transport=Scripted([])).route, 'openrouter')
        self.assertEqual(v2.LengthAwareAgent(sa.SarvamConfig(SARVAM_MODEL), runner.tool_definitions(), transport=Scripted([])).route, 'sarvam')

    def test_the_frozen_files_are_untouched(self):
        import hashlib
        plan = json.loads((Path(__file__).resolve().parents[1] / 'evidence/eval19-3/plan.json').read_text())
        for rel in ('src/supplychainworld/llm_adapter.py', 'src/supplychainworld/sarvam_adapter.py'):
            got = hashlib.sha256((Path(__file__).resolve().parents[1] / rel).read_bytes()).hexdigest()
            self.assertEqual(got, plan['harness_sha256'][rel], rel)


def sarvam_rig(cap_inr, ledger):
    spend = sa.SarvamSpend(cap_inr, ledger_path=ledger)
    return spend


class PropertySpend(unittest.TestCase):
    """The Sarvam transport reserves each call's worst case from the request's own max_tokens, so a raised cap is reserved raised."""

    @settings(max_examples=40)
    @given(st.integers(0, 3), POLICY.filter(lambda p: p.ceiling_tokens > 4096))
    def test_every_reservation_covers_the_cap_of_its_own_request_and_spend_never_passes_the_cap(self, cuts, policy):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = str(Path(tmp) / 'spend.jsonl')
            spend = sa.SarvamSpend(50.0, ledger_path=ledger)
            seen = []

            def base(request):
                body = json.loads(request['body'])
                return cut_reply(body['max_tokens']) if len(seen) <= cuts else tool_reply()

            sarvam = sa.SarvamTransport(base, spend)

            def transport(request):   # the reservation is sized on the request as it arrives, before fields are dropped
                seen.append((len(request['body']), json.loads(request['body'])['max_tokens']))
                return sarvam(request)

            cfg = sa.SarvamConfig(SARVAM_MODEL, max_output_tokens=4096, max_model_calls=40)
            agent, runner = new_agent(transport, cfg, policy)
            agent(runner.view())
            reserves = [json.loads(x) for x in Path(ledger).read_text().splitlines() if '"reserve"' in x]
            self.assertEqual(len(reserves), len(seen))
            for rec, (size, cap) in zip(reserves, seen):
                self.assertAlmostEqual(rec['worst_inr'], round(sa.price_inr(SARVAM_MODEL, size / sa.CHARS_PER_TOKEN_WORST, cap), 8), places=7)
            caps = [c for _, c in seen]
            self.assertEqual(caps, sorted(caps))                       # raised, never lowered within one decision
            self.assertLessEqual(spend.spent_inr, spend.cap_inr)

    def test_a_raised_cap_is_reserved_at_a_higher_price_than_the_base_cap(self):
        size = 20000
        low, high = sa.price_inr(SARVAM_MODEL, size, 4096), sa.price_inr(SARVAM_MODEL, size, 8192)
        self.assertGreater(high, low)

    def test_a_raised_cap_that_does_not_fit_the_inr_cap_is_refused_and_not_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            sent = []

            def base(request):
                sent.append(json.loads(request['body'])['max_tokens'])
                return cut_reply(sent[-1])

            # size the cap so the first (base) call fits and its settled cost leaves too little for the raised call
            probe_spend = sa.SarvamSpend(10000.0)
            probe_sizes = []
            sa.SarvamTransport(lambda r: (probe_sizes.append(len(r['body'])) or tool_reply()), probe_spend)(
                {'url': 'x', 'headers': {}, 'body': json.dumps({'model': SARVAM_MODEL, 'max_tokens': 4096, 'messages': ['x' * 20000]}).encode()})
            size = probe_sizes[0]
            cap = sa.price_inr(SARVAM_MODEL, size, 4096) * 1.6
            spend = sa.SarvamSpend(cap, ledger_path=str(Path(tmp) / 's.jsonl'))
            cfg = sa.SarvamConfig(SARVAM_MODEL, max_output_tokens=4096, max_model_calls=10, max_retries=0)
            agent, runner = new_agent(sa.SarvamTransport(base, spend), cfg, v2.LengthPolicy(ceiling_tokens=16384, growth=4))
            with self.assertRaises(la.AdapterError):
                agent(runner.view())
            self.assertLessEqual(spend.spent_inr, spend.cap_inr)
            self.assertLess(len(sent), 3)                              # the refused call never reached the base transport


class FuzzReplies(unittest.TestCase):
    FINISH = st.one_of(st.none(), st.integers(), st.floats(allow_nan=True), st.booleans(), st.lists(st.integers(), max_size=2),
                       st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
                       st.sampled_from(['length', 'LENGTH', 'length ', 'stop', 'tool_calls', 'content_filter', '', 'len\u0000gth', '長']))
    CONTENT = st.one_of(st.none(), st.just(''), st.just('  \n\t'), st.text(max_size=40), st.integers(), st.lists(st.text(max_size=5), max_size=3),
                        st.lists(st.dictionaries(st.text(max_size=3), st.text(max_size=3), max_size=2), max_size=2),
                        st.dictionaries(st.text(max_size=3), st.text(max_size=3), max_size=2))
    USAGE = st.one_of(st.none(), st.just({}), st.integers(), st.text(max_size=5),
                      st.fixed_dictionaries({'prompt_tokens': st.one_of(st.integers(), st.floats(allow_nan=True), st.text(max_size=3), st.none()),
                                             'completion_tokens': st.one_of(st.integers(min_value=-10 ** 30, max_value=10 ** 30),
                                                                            st.floats(allow_nan=True, allow_infinity=True), st.none()),
                                             'total_tokens': st.one_of(st.integers(min_value=-10 ** 30, max_value=10 ** 30), st.none())}))

    @settings(max_examples=200)
    @given(FINISH, CONTENT, USAGE, st.booleans())
    def test_odd_replies_never_crash_the_agent_and_a_cut_is_only_the_exact_pattern(self, finish, content, usage, with_calls):
        msg = {'role': 'assistant', 'content': content}
        if with_calls:
            msg['tool_calls'] = [{'id': 'c', 'type': 'function', 'function': {'name': 'advance_day', 'arguments': '{}'}}]
        body = {'choices': [{'message': msg, 'finish_reason': finish}], 'usage': usage}
        try:
            payload = json.dumps(body).encode()
        except (TypeError, ValueError):
            return
        replies = [(200, {}, payload)] * 8
        agent, runner = new_agent(lambda request: replies.pop(0))
        try:
            call = agent(runner.view())
        except la.AdapterError:
            call = 'error'
        self.assertTrue(call is None or call == 'error' or isinstance(call, dict))
        exact_cut = finish == 'length' and not with_calls and v2.text_is_empty(content)
        self.assertEqual(v2.is_cut_reply(body['choices'][0], msg), exact_cut)
        if call is None and exact_cut:
            self.assertEqual(agent.stop_reason, 'truncated')
        if call is None and not exact_cut and not with_calls:
            self.assertIn(agent.stop_reason, ('no_tool_call', 'token_limit', 'model_call_limit'))
        tel = agent.telemetry()
        json.dumps(tel, default=str)
        for c in agent.calls:
            self.assertLessEqual(c.get('max_tokens') or 0, v2.DEFAULT_CEILING_TOKENS)

    @given(st.one_of(st.none(), st.integers(), st.text(max_size=10), st.lists(st.integers()), st.dictionaries(st.text(max_size=3), st.integers())))
    def test_malformed_bodies_are_adapter_errors_not_crashes(self, body):
        try:
            payload = json.dumps(body).encode()
        except (TypeError, ValueError):
            return
        agent, runner = new_agent(lambda request: (200, {}, payload))
        try:
            agent(runner.view())
        except la.AdapterError:
            pass

    def test_huge_usage_numbers_stop_the_episode_on_the_token_limit_not_on_a_crash(self):
        big = {'choices': [{'message': {'role': 'assistant', 'content': None, 'tool_calls': [
            {'id': 'c', 'type': 'function', 'function': {'name': 'advance_day', 'arguments': '{}'}}]}, 'finish_reason': 'tool_calls'}],
               'usage': {'prompt_tokens': 10 ** 40, 'completion_tokens': 10 ** 40, 'total_tokens': 10 ** 40}}
        agent, runner = new_agent(lambda request: (200, {}, json.dumps(big).encode()))
        runner.attempt(agent(runner.view()))
        self.assertIsNone(agent(runner.view()))
        self.assertEqual(agent.stop_reason, 'token_limit')

    def test_a_cut_tool_call_with_broken_arguments_is_forwarded_for_the_runner_to_refuse(self):
        msg = {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'c', 'type': 'function',
                                                                      'function': {'name': 'commit_recovery', 'arguments': '{"choice": "exped'}}]}
        body = {'choices': [{'message': msg, 'finish_reason': 'length'}], 'usage': {'prompt_tokens': 1, 'completion_tokens': 4096}}
        agent, runner = new_agent(lambda request: (200, {}, json.dumps(body).encode()))
        call = agent(runner.view())
        self.assertEqual(call['tool'], 'commit_recovery')
        self.assertIsInstance(call['arguments'], str)
        self.assertTrue(agent.calls[-1]['malformed_arguments'])


class EndToEnd(unittest.TestCase):
    def run_episode(self, n, **kw):
        base = CutFirst(n)
        g = t2.guarded(base, private_strings=list(FIXTURES))
        g.model, g.phase = MODEL, 's01'
        raw = v2.run_s01_episode(FX, MODEL, g, sleep=lambda s: None, **kw)
        return raw, ev3.grade_s01(FX, raw), g, base

    def test_a_cut_reply_gets_the_length_nudge_and_a_raised_cap_and_the_episode_still_completes_verified(self):
        for n in (1, 2):
            raw, grade, g, base = self.run_episode(n)
            self.assertEqual(grade['status'], 'complete', n)
            self.assertTrue(grade['verifier_feasible'] and grade['replay_reproduced'], n)
            self.assertEqual(grade['observation_leaks'], [], n)
            self.assertEqual(g.leak_flags, [], n)
            caps = [b['max_tokens'] for b in base.bodies[:n + 1]]
            self.assertEqual(caps, [4096, 8192, 8192][:n + 1])
            nudged = base.bodies[1]['messages'][-1]
            self.assertEqual(nudged['content'], v2.LENGTH_NUDGE)
            self.assertIn('cut off', nudged['content'])
            self.assertIn('short single tool call', nudged['content'])
            tel = raw['telemetry']
            self.assertEqual(tel['truncated_replies'], n)
            self.assertEqual(tel['max_tokens_by_call'][:n + 1], caps)
            self.assertEqual(sum(1 for c in tel['calls'] if c['finish_reason'] == 'length'), n)
            self.assertIsNone(tel['stop_reason'])

    def test_three_cuts_in_a_row_stop_as_truncated_not_no_tool_call(self):
        raw, grade, _, base = self.run_episode(3)
        self.assertEqual(raw['telemetry']['stop_reason'], 'truncated')
        self.assertEqual(raw['telemetry']['failure']['error_class'], 'truncated')
        self.assertEqual(grade['status'], 'agent_stopped')
        self.assertEqual(len(base.bodies), 3)
        self.assertEqual([b['max_tokens'] for b in base.bodies], [4096, 8192, 8192])

    def test_the_frozen_adapter_classes_the_same_three_cuts_as_no_tool_call(self):
        base = CutFirst(3)
        g = t2.guarded(base, private_strings=list(FIXTURES))
        g.model, g.phase = MODEL, 's01'
        raw = ev3.run_s01_episode(FX, MODEL, g, sleep=lambda s: None)
        self.assertEqual(raw['telemetry']['stop_reason'], 'no_tool_call')              # the G1 defect, still in the frozen path
        self.assertEqual([b['max_tokens'] for b in base.bodies], [4096, 4096, 4096])   # and the cap never grew

    def test_a_policy_of_zero_length_nudges_stops_on_the_first_cut(self):
        raw, grade, _, base = self.run_episode(1, length_policy=v2.LengthPolicy(max_length_nudges=0))
        self.assertEqual(raw['telemetry']['stop_reason'], 'truncated')
        self.assertEqual(len(base.bodies), 1)

    def test_the_manifest_records_the_policy_and_the_nudge(self):
        raw = self.run_episode(0)[0]
        self.assertEqual(raw['manifest']['length_policy']['nudge_text'], v2.LENGTH_NUDGE)
        self.assertEqual(raw['manifest']['length_policy']['ceiling_tokens'], v2.DEFAULT_CEILING_TOKENS)

    def test_text_layer_v6_runs_too(self):
        raw, grade, _, _ = self.run_episode(1, text_layer='v6')
        self.assertEqual(grade['status'], 'complete')

    def test_sarvam_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = str(Path(tmp) / 'spend.jsonl')
            spend = sa.SarvamSpend(sa.CAP_INR, ledger_path=ledger)
            base = CutFirst(2)
            g = t2.guarded(sa.SarvamTransport(base, spend), private_strings=list(FIXTURES))
            g.model, g.phase = SARVAM_MODEL, 's01'
            raw = v2.run_s01_episode(FX, SARVAM_MODEL, g, provider='sarvam', sleep=lambda s: None)
            grade = ev3.grade_s01(FX, raw)
            self.assertEqual(grade['status'], 'complete')
            self.assertTrue(grade['verifier_feasible'] and grade['replay_reproduced'])
            self.assertEqual(raw['manifest']['provider'], 'sarvam')
            reserves = [json.loads(x) for x in Path(ledger).read_text().splitlines() if '"reserve"' in x]
            settles = [json.loads(x) for x in Path(ledger).read_text().splitlines() if '"settle"' in x]
            self.assertEqual(len(reserves), len(base.bodies))
            self.assertEqual(len(settles), len(reserves))
            self.assertGreater(reserves[1]['worst_inr'], reserves[0]['worst_inr'] - 1e-9)   # raised cap reserved higher
            for r, s in zip(reserves, settles):
                self.assertLessEqual(s['cost_inr'], r['worst_inr'] + 1e-9)                   # the reservation covered the real cost
            self.assertLessEqual(spend.spent_inr, spend.cap_inr)
            self.assertEqual([b['max_tokens'] for b in base.bodies[:3]], [4096, 8192, 8192])

    def test_openrouter_route_refuses_a_paid_id(self):
        with self.assertRaises(la.ModelNotAllowedError):
            v2.run_s01_episode(FX, 'openai/gpt-4o', Scripted([]), sleep=lambda s: None)

    def test_a_bad_provider_or_text_layer_is_refused(self):
        with self.assertRaises(ValueError):
            v2.run_s01_episode(FX, MODEL, Scripted([]), provider='other')
        with self.assertRaises(ValueError):
            v2.run_s01_episode(FX, MODEL, Scripted([]), text_layer='v9')


if __name__ == '__main__':
    unittest.main()
