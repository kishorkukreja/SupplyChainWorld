"""Tests for the model-facing side of eval19-5 (`eval19_v5`): the v0.7 prompt, tools, length-aware agent and grading.
No network, no key: mocked transports only. Order of evidence (CLAUDE.md): property, fuzz, end to end, pinned examples.

Traceability:
  a model that reads only the request rebuilds the true view at every step, any window ..... PropertyViews
  nothing hidden is ever sent; every rule sentence is stated ................................. PropertyViews, PromptText
  cap sent is between base and ceiling; a cut run recovers or stops as `truncated` ........... PropertyCuts, E2E.test_a_cut_reply_...
  hostile or broken model replies never crash, never leave a zero quantity accepted .......... FuzzModel
  damaged observations end the episode as agent_error, never as a crash ...................... FuzzObservations
  every episode completes, verifies on the independent v0.7 checker, replays, leak free ...... E2E.test_every_fixture_...
  final-day scorecard text, read_state result, zero-quantity refusal ......................... E2E
  Sarvam reserves the raised cap; OpenRouter paid ids and unknown Sarvam ids refused ......... E2E.test_spend_...
  grading is the independent checker, not a simulator flag ................................... E2E.test_grading_...
"""
import copy
import json
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from support.eval19_v5_fixtures import KEY, MODEL, PolicyModelV5, cut_reply, reply, view_from_messages

from supplychainworld import eval19 as ev
from supplychainworld import eval19_v4 as ev4
from supplychainworld import eval19_v5 as e5
from supplychainworld import llm_adapter as la
from supplychainworld import llm_adapter_v2 as lv2
from supplychainworld import sarvam_adapter as sa
from supplychainworld.agent_runner_v5 import POLICIES_V5
from supplychainworld.agent_runner_v7 import ObservableRunnerV7
from supplychainworld.dynamic_demo_v7 import factory

FIXTURES = {f['fixture_id']: f for f in e5.load_fixtures()}
IDS = sorted(FIXTURES)
PRIVATE = list(FIXTURES)


def guarded(base, model=MODEL, **kw):
    g = ev.Guard(base, sleep=lambda s: None, min_interval=0.0, private_strings=kw.pop('private_strings', PRIVATE), **kw)
    g.model, g.phase = model, 's01'
    return g


def episode(fid, transport, **kw):
    f = FIXTURES[fid]
    model = kw.pop('model', MODEL)
    raw = e5.run_s01_episode(f, model, guarded(transport, model=model), sleep=lambda s: None, **kw)
    return f, raw, e5.grade_s01(f, raw)


# --------------------------------------------------------------------------- property

class PropertyViews(unittest.TestCase):
    @settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.sampled_from(IDS), st.sampled_from(POLICIES_V5), st.integers(1, 12))
    def test_a_model_that_reads_only_the_request_rebuilds_the_true_view_at_every_step_for_any_window(self, fid, policy, window):
        model = PolicyModelV5(policy)
        f, raw, grade = episode(fid, model, config_over={'memory_window': window})
        self.assertEqual(grade['status'], 'complete')
        attempts = raw['transcript']['attempts']
        self.assertEqual(len(model.bodies), len(attempts))
        for i, text in enumerate(model.bodies):
            view, step = view_from_messages(json.loads(text)['messages'])
            self.assertEqual(step, i)
            true = attempts[i]['view_before']
            for key in ('state', 'rules', 'lateness_cost', 'tools'):
                self.assertEqual(view[key], true[key], (i, key, window))

    @settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.sampled_from(IDS), st.sampled_from(POLICIES_V5))
    def test_no_request_carries_a_hidden_key_a_private_marker_or_a_fixture_name(self, fid, policy):
        model = PolicyModelV5(policy)
        episode(fid, model)
        for text in model.bodies:
            for marker in list(ev.PRIVATE_MARKERS) + PRIVATE:
                self.assertNotIn(marker, text)
        f, raw, grade = episode(fid, PolicyModelV5(policy))
        self.assertEqual(grade['observation_leaks'], [])

    @settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.sampled_from(IDS), st.sampled_from(POLICIES_V5))
    def test_after_the_first_message_the_model_is_sent_changes_not_the_whole_view(self, fid, policy):
        model = PolicyModelV5(policy)
        episode(fid, model)
        last = json.loads(model.bodies[-1])['messages']
        tools = [json.loads(m['content']) for m in last if m['role'] == 'tool']
        self.assertTrue(tools and all(t['mode'] == 'delta' and 'state' not in t and 'rules' not in t for t in tools))
        full = json.loads(last[1]['content'].split(': ', 1)[1])['observation']
        self.assertEqual(full['mode'], 'full')
        self.assertLess(max(len(m['content']) for m in last if m['role'] == 'tool'), len(last[1]['content']) / 3)


class PromptText(unittest.TestCase):
    def test_every_rule_sentence_is_in_the_system_prompt_and_in_the_descriptions_of_its_tools(self):
        for rid, sentence in e5.RULES_V5.items():
            self.assertIn(sentence, e5.S01_SYSTEM_PROMPT_V5, rid)
        for tool, rules in e5.TOOL_RULES_V5.items():
            for rid in rules:
                self.assertIn(e5.RULES_V5[rid], e5.S01_DESCRIPTIONS_V5[tool], (tool, rid))

    def test_the_prompt_says_how_changes_work_and_names_the_three_world_changes_and_the_final_day(self):
        p = e5.S01_SYSTEM_PROMPT_V5
        for phrase in ('mode "full"', 'mode "delta"', '"changes"', '{"replace": X}', '"append"', 'read_state', 'lateness_cost',
                       'above zero', 'advance_day', ev4.FINAL_DAY_WAY_FORWARD):
            self.assertIn(phrase, p)
        self.assertNotIn('already included after every call', p)   # the v0.6 sentence that would now be false
        self.assertNotIn('0 or more', p)

    def test_the_release_schema_offers_nothing_below_one(self):
        f = FIXTURES[IDS[0]]
        runner = ObservableRunnerV7(factory(f)())
        tools = {t['function']['name']: t for t in e5.s01_tools(runner.tool_definitions())}
        self.assertEqual(tools['release_production']['function']['parameters']['properties']['quantity']['minimum'], 1)
        self.assertEqual(tools['commit_recovery']['function']['parameters']['properties']['quantity']['minimum'], 1)
        self.assertEqual(set(tools), {'read_state', 'read_recovery_offers', 'read_scorecard', 'commit_recovery',
                                      'release_production', 'advance_day'})

    def test_the_prompt_and_tools_carry_no_private_marker(self):
        text = e5.S01_SYSTEM_PROMPT_V5 + json.dumps(e5.S01_DESCRIPTIONS_V5)
        for marker in list(ev.PRIVATE_MARKERS) + PRIVATE:
            self.assertNotIn(marker, text)


class Scripted:
    """Mock transport that plays 'cut' or 'tool' in order, then falls back to a policy model. Records every request body."""

    def __init__(self, script, policy='combo_on_alert'):
        self.script, self.bodies, self.inner = list(script), [], PolicyModelV5(policy)

    def __call__(self, request):
        body = json.loads(request['body'].decode())
        self.bodies.append(body)
        kind = self.script.pop(0) if self.script else 'tool'
        if kind == 'cut':
            return cut_reply(body['max_tokens'])
        return self.inner(request)


class PropertyCuts(unittest.TestCase):
    @settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.lists(st.sampled_from(['cut', 'tool']), max_size=40), st.sampled_from(['openrouter', 'sarvam']))
    def test_every_cap_sent_is_between_base_and_ceiling_and_the_episode_always_ends_cleanly(self, script, provider):
        t = Scripted(script)
        model = 'sarvam-105b' if provider == 'sarvam' else MODEL
        spend = sa.SarvamSpend(sa.CAP_INR)
        base = sa.SarvamTransport(t, spend) if provider == 'sarvam' else t
        g = guarded(base, model=model)
        f = FIXTURES['s07-sudden-5d']
        raw = e5.run_s01_episode(f, model, g, provider=provider, sleep=lambda s: None)
        grade = e5.grade_s01(f, raw)
        for b in t.bodies:
            self.assertTrue(ev.MAX_OUTPUT_TOKENS <= b['max_tokens'] <= lv2.DEFAULT_CEILING_TOKENS, b['max_tokens'])
        self.assertIn(raw['transcript']['status'], ('complete', 'agent_stopped'))
        self.assertTrue(grade['replay_reproduced'] and not grade['observation_leaks'])
        if grade['no_attempts']:      # the checker calls a run with nothing recorded observation_malformed; nothing else is wrong
            self.assertEqual(grade['hard_violation_codes'], ['observation_malformed'])
        else:
            self.assertTrue(grade['verifier_feasible'], grade['hard_violation_codes'])
        if raw['transcript']['status'] != 'complete':
            self.assertEqual(raw['telemetry']['stop_reason'], 'truncated')
            self.assertTrue(grade['scenario_change_counts']['lost_to_output_cap'])
        self.assertLessEqual(spend.spent_inr, sa.CAP_INR)


# --------------------------------------------------------------------------- fuzz

HOSTILE_ARGS = st.one_of(st.none(), st.integers(-10 ** 12, 10 ** 12), st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=20),
                         st.lists(st.integers(), max_size=3), st.dictionaries(st.text(max_size=6), st.integers(), max_size=3))
TOOLS = ['read_state', 'read_recovery_offers', 'read_scorecard', 'commit_recovery', 'release_production', 'advance_day',
         'no_such_tool', '', 'delete_everything']


class FuzzModel(unittest.TestCase):
    @settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.lists(st.tuples(st.sampled_from(TOOLS), st.dictionaries(st.sampled_from(['quantity', 'choice', 'section', 'action_id', 'x']),
                                                                      HOSTILE_ARGS, max_size=3)), max_size=60),
           st.sampled_from(IDS))
    def test_hostile_tool_calls_never_crash_and_a_quantity_below_one_is_never_accepted(self, calls, fid):
        seq = iter(calls)

        def model(request):
            try:
                tool, args = next(seq)
            except StopIteration:
                tool, args = 'advance_day', {}
            return reply(tool, args)
        f, raw, grade = episode(fid, model)
        self.assertEqual(grade['scenario_change_counts']['zero_quantity_accepted'], 0)
        self.assertEqual(grade['observation_leaks'], [])
        self.assertTrue(grade['replay_reproduced'])
        self.assertTrue(grade['verifier_feasible'], grade['hard_violation_codes'])

    @settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.lists(st.sampled_from(['prose', 'junk', 'empty', 'badargs', 'norm']), max_size=40))
    def test_broken_replies_end_the_episode_cleanly(self, kinds):
        seq, inner = iter(kinds), PolicyModelV5()

        def model(request):
            k = next(seq, 'norm')
            if k == 'prose':
                return 200, {}, json.dumps({'choices': [{'message': {'content': 'I would wait.'}, 'finish_reason': 'stop'}]}).encode()
            if k == 'junk':
                return 200, {}, b'{"choices": 5}'
            if k == 'empty':
                return 200, {}, json.dumps({'choices': [{'message': {'content': None}, 'finish_reason': 'stop'}]}).encode()
            if k == 'badargs':
                msg = {'tool_calls': [{'id': 'x', 'type': 'function', 'function': {'name': 'release_production', 'arguments': '{not json'}}]}
                return 200, {}, json.dumps({'choices': [{'message': msg, 'finish_reason': 'tool_calls'}]}).encode()
            return inner(request)
        f, raw, grade = episode('s07-sudden-5d', model)
        self.assertTrue(grade['verifier_feasible'] and grade['replay_reproduced'])
        self.assertEqual(grade['scenario_change_counts']['zero_quantity_accepted'], 0)


class FuzzObservations(unittest.TestCase):
    @settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(st.integers(0, 8), st.sampled_from(['drop_step', 'dup_step', 'bad_mode', 'bad_changes', 'not_a_dict', 'drop_clock']))
    def test_a_damaged_observation_ends_the_episode_as_agent_error_and_the_record_still_grades(self, at, how):
        f = FIXTURES['s07-sudden-5d']
        runner = ObservableRunnerV7(factory(f)())
        agent = e5.AgentV5(e5.s01_config(MODEL, f['horizon_days']), runner.tool_definitions(), transport=guarded(PolicyModelV5()),
                           sleep=lambda s: None)
        n = {'i': 0}

        def damaged(obs):
            n['i'] += 1
            if n['i'] - 1 == at:
                obs = copy.deepcopy(obs)
                if how == 'drop_step':
                    obs.pop('step', None)
                elif how == 'dup_step':
                    obs['step'] = max(0, obs['step'] - 1)
                elif how == 'bad_mode':
                    obs['mode'] = 'weird'
                elif how == 'bad_changes':
                    obs['changes'] = {'state': {'nope': 1}} if obs['mode'] == 'delta' else 5
                elif how == 'not_a_dict':
                    obs = [obs]
                elif how == 'drop_clock':
                    obs.pop('clock', None)
            return agent(obs)
        runner._world.reset()
        t = runner.run(damaged, reset=False)
        self.assertIn(t['status'], ('agent_error', 'complete'))
        if t['status'] == 'agent_error':
            self.assertEqual(t['attempts'][-1]['category'], 'agent_error')


# --------------------------------------------------------------------------- end to end

class E2E(unittest.TestCase):
    def test_every_fixture_and_policy_completes_verifies_replays_and_is_leak_free_on_both_routes(self):
        for fid in IDS:
            for provider, model in (('openrouter', MODEL), ('sarvam', 'glm5.3-flash')):
                with self.subTest(fixture=fid, provider=provider):
                    spend = sa.SarvamSpend(sa.CAP_INR)
                    base = PolicyModelV5('staged_revisit')
                    g = guarded(sa.SarvamTransport(base, spend) if provider == 'sarvam' else base, model=model)
                    f = FIXTURES[fid]
                    raw = e5.run_s01_episode(f, model, g, provider=provider, sleep=lambda s: None)
                    grade = e5.grade_s01(f, raw)
                    self.assertEqual(grade['status'], 'complete')
                    self.assertTrue(grade['verifier_feasible'] and grade['verifier_complete'] and grade['replay_reproduced'])
                    self.assertEqual(grade['observation_leaks'], [])
                    self.assertEqual(grade['hard_violation_codes'], [])
                    self.assertEqual(raw['manifest']['harness_version'], 'eval19-5')
                    if provider == 'sarvam':
                        self.assertGreater(spend.spent_inr, 0)
                        self.assertEqual(raw['manifest']['provider'], 'sarvam')

    def test_the_final_day_scorecard_refusal_text_is_the_clear_one_and_the_record_keeps_the_runner_reason(self):
        seq = iter(['read_scorecard'])
        inner = PolicyModelV5()

        def model(request):
            view, step = view_from_messages(json.loads(request['body'])['messages'])
            if view['clock']['is_final_day'] and next(seq, None):
                return reply('read_scorecard', {})
            return inner(request)
        bodies = []
        f, raw, grade = episode('s07-sudden-5d', lambda r: bodies.append(r['body']) or model(r))
        self.assertEqual(grade['status'], 'complete')
        self.assertEqual(grade['scenario_change_counts']['final_day_scorecard_refusals'], 1)
        refused = next(a for a in raw['transcript']['attempts'] if a['tool'] == 'read_scorecard')
        self.assertIn('scorecard requires completed episode', refused['reason'])      # the recorded runner reason is unchanged
        shown = json.loads(bodies[refused['seq']])['messages'][-1]['content']
        self.assertIn(ev4.SCORECARD_REFUSAL_V7, shown)
        self.assertNotIn('requires completed episode', shown)
        self.assertEqual(raw['transcript']['attempts'][refused['seq']]['tool'], 'advance_day')   # recovered on the next call

    def test_read_state_returns_the_complete_view_the_model_can_check_against_its_own(self):
        inner, asked = PolicyModelV5(), {}

        def model(request):
            msgs = json.loads(request['body'])['messages']
            view, step = view_from_messages(msgs)
            if step == 2 and 'q' not in asked:
                asked['q'] = True
                return reply('read_state', {'section': 'all'})
            if asked.get('q') and 'a' not in asked:
                asked['a'] = json.loads(msgs[-1]['content'])
                asked['view'] = view
            return inner(request)
        f, raw, grade = episode('s07-warned-delayed-10d', model)
        self.assertEqual(grade['status'], 'complete')
        self.assertEqual(asked['a']['read_state_result']['state'], asked['view']['state'])
        self.assertEqual(asked['a']['read_state_result']['rules'], asked['view']['rules'])

    def test_a_zero_quantity_release_is_refused_by_the_world_changes_nothing_and_the_episode_goes_on(self):
        inner, sent = PolicyModelV5(), {}

        def model(request):
            view, step = view_from_messages(json.loads(request['body'])['messages'])
            if step == 1 and not sent:
                sent['x'] = True
                return reply('release_production', {'quantity': 0})
            if step == 2 and 'y' not in sent:
                sent['y'] = True
                return reply('release_production', {'quantity': -3})
            return inner(request)
        f, raw, grade = episode('s07-sudden-5d', model)
        self.assertEqual(grade['status'], 'complete')
        c = grade['scenario_change_counts']
        self.assertEqual((c['zero_quantity_refusals'], c['zero_quantity_accepted']), (2, 0))
        self.assertTrue(grade['verifier_feasible'] and grade['replay_reproduced'])
        for a in raw['transcript']['attempts']:
            if not a['accepted'] and 'above zero' in str(a['reason']):
                self.assertEqual(a['state_changes'], {})

    def test_a_cut_reply_gets_the_length_nudge_and_a_larger_cap_and_the_run_recovers(self):
        t = Scripted(['cut'])
        f, raw, grade = episode('s07-sudden-5d', t)
        self.assertEqual(grade['status'], 'complete')
        self.assertEqual(raw['telemetry']['truncated_replies'], 1)
        self.assertEqual([b['max_tokens'] for b in t.bodies[:2]], [ev.MAX_OUTPUT_TOKENS, 2 * ev.MAX_OUTPUT_TOKENS])
        self.assertEqual(t.bodies[1]['messages'][-1]['content'], lv2.LENGTH_NUDGE)
        self.assertEqual(t.bodies[2]['max_tokens'], ev.MAX_OUTPUT_TOKENS)          # back to the base after a tool call
        self.assertFalse(grade['scenario_change_counts']['lost_to_output_cap'])

    def test_three_cuts_in_a_row_stop_the_episode_as_truncated_and_it_counts_as_lost_to_the_cap(self):
        f, raw, grade = episode('s07-sudden-5d', Scripted(['cut'] * 9))
        self.assertEqual(grade['status'], 'agent_stopped')
        self.assertEqual(raw['telemetry']['stop_reason'], 'truncated')
        self.assertTrue(grade['scenario_change_counts']['lost_to_output_cap'])
        self.assertEqual(grade['valid_actions'], 0)

    def test_spend_sarvam_reserves_the_raised_cap_and_refuses_a_call_that_does_not_fit(self):
        spend = sa.SarvamSpend(0.05)
        t = Scripted(['cut'])
        g = guarded(sa.SarvamTransport(t, spend), model='sarvam-105b')
        f = FIXTURES['s07-sudden-5d']
        raw = e5.run_s01_episode(f, 'sarvam-105b', g, provider='sarvam', cap_inr=0.05, sleep=lambda s: None)
        self.assertLessEqual(spend.spent_inr, 0.05 + 1e-9)
        raised = [b for b in t.bodies if b['max_tokens'] > ev.MAX_OUTPUT_TOKENS]
        self.assertTrue(raised or raw['transcript']['status'] != 'complete')
        # a reservation for the raised cap is bigger than one for the base cap
        body = json.dumps({'model': 'sarvam-105b', 'max_tokens': 8192, 'messages': []})
        self.assertGreater(sa.price_inr('sarvam-105b', len(body), 8192), sa.price_inr('sarvam-105b', len(body), 4096))
        tiny = sa.SarvamSpend(0.0001)
        sent = []
        status, _, _ = sa.SarvamTransport(lambda r: sent.append(r) or (200, {}, b'{}'), tiny)(
            {'body': json.dumps({'model': 'sarvam-105b', 'max_tokens': 8192, 'messages': [{'content': 'x' * 5000}]}).encode()})
        self.assertEqual((status, sent), (402, []))

    def test_spend_openrouter_paid_ids_and_unknown_sarvam_ids_are_refused_before_any_request(self):
        sent = []
        f = FIXTURES['s07-sudden-5d']
        for provider, model in (('openrouter', 'openai/gpt-4o'), ('openrouter', 'baidu/ernie-5.5-flash-preview'), ('sarvam', 'sarvam-m'),
                                ('sarvam', 'glm5.3'), ('openrouter', 'sarvam-105b')):
            with self.subTest(model=model), self.assertRaises(la.ModelNotAllowedError):
                e5.run_s01_episode(f, model, lambda r: sent.append(r) or (500, {}, b''), provider=provider, sleep=lambda s: None)
        self.assertEqual(sent, [])

    def test_the_flint_id_is_allowed_on_the_free_route(self):
        e5.s01_config('recursive/flint-v1.0:free', 5, provider='openrouter')

    def test_grading_is_the_independent_checker_a_tampered_observation_or_history_is_not_feasible(self):
        f, raw, grade = episode('s07-warned-delayed-10d', PolicyModelV5())
        self.assertTrue(grade['verifier_feasible'])
        bad = copy.deepcopy({k: v for k, v in raw.items() if k != 'world'})
        bad['world'] = raw['world']
        bad['transcript']['attempts'][3]['observation']['clock']['current_day'] += 1
        self.assertFalse(e5.grade_s01(f, bad)['verifier_feasible'])
        forged = copy.deepcopy({k: v for k, v in raw.items() if k != 'world'})
        forged['world'] = raw['world']
        forged['transcript']['attempts'][-1]['view_before']['state']['penalties'] += 7
        self.assertFalse(e5.grade_s01(f, forged)['verifier_feasible'])
        src = Path(e5.__file__).read_text()
        self.assertIn('verify_run(', src)
        self.assertNotIn('dynamic_v7', src.split('def grade_s01')[1])          # no simulator transition code in grading

    def test_the_leak_scan_catches_a_hidden_key_in_what_the_model_was_shown(self):
        f, raw, grade = episode('s07-warned-delayed-10d', PolicyModelV5())
        raw = dict(raw, observed=copy.deepcopy(raw['observed']))
        raw['observed'][2]['changes'] = {'state': {'added': {'delay_outcome': 'delay'}}}
        self.assertTrue(e5.scan_shown(f, raw))
        raw2 = dict(raw, manifest=dict(raw['manifest'], system_prompt=raw['manifest']['system_prompt'] + ' ' + f['fixture_id']))
        self.assertTrue(e5.scan_shown(f, raw2))

    def test_no_key_appears_in_the_record(self):
        f, raw, grade = episode('s07-sudden-5d', PolicyModelV5(), api_key=KEY)
        blob = json.dumps({k: v for k, v in raw.items() if k != 'world'}, default=str) + json.dumps(grade, default=str)
        self.assertNotIn(KEY, blob)


if __name__ == '__main__':
    unittest.main()
