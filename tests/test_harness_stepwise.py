"""Issue #172: the full harness paced one decision at a time (switch `stepwise`), the episode that ends when the game ends, and the
longer reply ceiling. No real model call.

The 2026-12-31 benchmark (run 31475b9c972a) showed the models playing the whole game inside the first message, so the manager, the plan
and the advisor almost never acted, and Pi kept sending requests after the game was over. Property tests first (random policies against
the real S01 world: the plan comes before the first action, every action happens inside a decision, the record matches the world, the
checker and replay accept it), then fuzz (junk events, junk switch values), then whole episodes through stock Pi with a stand-in model at
the network edge. These tests say nothing about model ability.
"""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_context as hx
from supplychainworld import harness_manager as hmg
from supplychainworld import harness_model_shim as hm
from supplychainworld import harness_pi_runner as pr
from supplychainworld import harness_profiles as hprof
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v8 import replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_manager import FIXTURE_IDS, ON, SLOW, run_checks, say, sensible, switches_for_builder, toolcall_events, view_of
from test_harness_model_shim import Edge, reply
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
STEP = dict(ON, plan='start_only', skills='on', context_package='v0.8_package', tool_set='v0.8', stepwise='on')
# the configuration hashes every earlier run and plan carries; a stepwise switch that is off must leave them exactly as they were
PINNED = {'pi_bare_v9': '0e2f07b0009c4221481effab1e3bb1a1fc1714623fcb6292abf7848d7b571052',
          'full_v3_v9': 'd785776ae0ecb33795eb471c85aa763df552837c7e94c7c6ae3c9253e14d274a',
          'full_v2_v9': '6fff546d7da8e44297bcda7055c89115d48c944c2f3bab88d75a63411c32a09c',
          'full_v1_v9': '8a14159991667706f2cfb91cc792d95d36d2955b21fad6b8e78d2f3d83a04102'}


def has_opening(text):
    return '"kind":"first"' in text or 'Initial observation:' in text


class Fake:
    """Stands in for PiRpcSession. Acts only when a DECISION asks (the model does what it is asked and nothing else), records every prompt."""

    def __init__(self, fixture, policy, out_dir=None, plan_text='Watch the delay. Protect the key order.'):
        self.world = w.WorldSessionV8(fixture, out_dir)
        self.policy, self.plan_text, self.prompts = policy, plan_text, []

    def prompt(self, text):
        self.prompts.append(text)
        m = re.search(r'Decision "([\w ]+)", day', text)
        if not m:
            return say(self.plan_text) if 'write a short plan' in text else say('ok')
        return toolcall_events(self.world, self.policy(m.group(1), self.world)) + say('done')


def run_episode(fixture_id, policy=sensible, switches=STEP, out_dir=None, session=None):
    fixture = w.fixture_by_id(fixture_id)
    sess = session or Fake(fixture, policy, out_dir=out_dir)
    builder = hx.ContextBuilder(switches_for_builder(switches), fixture_id=fixture_id)
    builder.observe(w.WorldSessionV8(fixture).initial_observation())
    ep = hmg.ManagedEpisode(sess, builder, switches)
    return fixture, sess, builder, ep, ep.run()


class Switch(unittest.TestCase):
    def test_an_off_stepwise_switch_leaves_every_earlier_configuration_hash_as_it_was(self):
        for name, want in PINNED.items():
            self.assertEqual(hprof.config_hash_for(name), want, name)

    def test_the_new_profile_differs_only_by_the_switch_and_names_what_the_hash_covers(self):
        v3, v4 = hprof.config_for('full_v3_v9'), hprof.config_for('full_v4_v9')
        self.assertNotEqual(hc.config_hash(v3), hc.config_hash(v4))
        self.assertNotIn('stepwise', v3['stage4'])
        self.assertEqual(v4['stage4']['switches']['stepwise'], 'on')
        self.assertEqual(v4['stage4']['stepwise']['pi_max_tokens'], hmg.STEPWISE_MAX_TOKENS)
        keep = lambda c: {k: v for k, v in c['stage4'].items() if k not in ('switches', 'stepwise', 'decisions_sha256')}
        self.assertEqual(keep(v4), keep(v3))                                   # skills, templates and limits are the same; only the decision list differs
        self.assertNotEqual(v4['stage4']['decisions_sha256'], v3['stage4']['decisions_sha256'])
        self.assertEqual(v3['tools'], v4['tools'])
        self.assertEqual(v3['system_prompt_sha256'], v4['system_prompt_sha256'])      # the suffix is in the stage 4 section, not a new prompt file

    def test_changed_suffix_or_opening_text_changes_the_hash(self):
        before = hc.config_hash(hprof.config_for('full_v4_v9'))
        old = dict(hmg.STEPWISE_TEMPLATES)
        try:
            for key in old:
                hmg.STEPWISE_TEMPLATES[key] = old[key] + ' '
                self.assertNotEqual(hc.config_hash(hprof.config_for('full_v4_v9')), before, key)
                hmg.STEPWISE_TEMPLATES[key] = old[key]
        finally:
            hmg.STEPWISE_TEMPLATES.update(old)
        self.assertEqual(hc.config_hash(hprof.config_for('full_v4_v9')), before)

    def test_stepwise_needs_the_manager_and_only_takes_off_or_on(self):
        with self.assertRaises(hc.NotBuiltYet):
            hmg.validate_stage4({'state_record': 'on', 'stepwise': 'on'})
        for bad in ('yes', 'ON', '', 1, None, True):
            with self.assertRaises(ValueError):
                hmg.validate_stage4(dict(ON, stepwise=bad))

    @given(st.text(max_size=12))
    @settings(max_examples=60, deadline=None)
    def test_fuzz_any_other_stepwise_value_is_refused_cleanly(self, value):
        if value in ('off', 'on'):
            return
        with self.assertRaises(ValueError):
            hmg.validate_stage4(dict(ON, stepwise=value))

    def test_the_pacing_suffix_goes_on_the_system_prompt_only_for_a_stepwise_profile(self):
        with tempfile.TemporaryDirectory() as d:
            base = hmg.validate_stage4(STEP)[1]
            plain = pr.PiRpcSession(base_url='http://127.0.0.1:1/v1', model_id='m', workdir=str(Path(d) / 'a'), switches=base,
                                    mcp_args=hc.world_server_args(base, 's07-sudden-5d', Path(d) / 'w'))
            paced = pr.PiRpcSession(base_url='http://127.0.0.1:1/v1', model_id='m', workdir=str(Path(d) / 'b'), switches=base, max_tokens=hmg.STEPWISE_MAX_TOKENS,
                                    system_suffix=hmg.STEPWISE_TEMPLATES['system_suffix'], mcp_args=hc.world_server_args(base, 's07-sudden-5d', Path(d) / 'w'))
            self.assertNotIn('HOW THIS RUN IS PACED', plain.system_prompt)
            self.assertTrue(paced.system_prompt.startswith(plain.system_prompt))
            self.assertIn('HOW THIS RUN IS PACED', paced.system_prompt)
            self.assertEqual(plain.config_hash, paced.config_hash)          # the suffix is pinned by the stage 4 section, not by the Pi config
            self.assertEqual(json.loads((plain.agent_dir / 'models.json').read_text())['providers'][pr.PROVIDER]['models'][0]['maxTokens'], 4096)
            self.assertEqual(json.loads((paced.agent_dir / 'models.json').read_text())['providers'][pr.PROVIDER]['models'][0]['maxTokens'], hmg.STEPWISE_MAX_TOKENS)


class DecisionList(unittest.TestCase):
    def test_version_2_keeps_the_structure_of_version_1_and_only_offers_real_tools(self):
        from supplychainworld import harness_advisor as hadv
        from supplychainworld import harness_whatif as wi
        v1 = hmg.load_decisions(hmg.MANAGER_DIR / 'decisions_s01.json')['decisions']
        v2 = hmg.load_decisions(hmg.MANAGER_DIR / 'decisions_s01_v2.json')['decisions']
        self.assertEqual([d['id'] for d in v1], [d['id'] for d in v2])
        for a, b in zip(v1, v2):
            self.assertEqual((a['due'], a['slice'], a['skills']), (b['due'], b['slice'], b['skills']), a['id'])
            self.assertTrue(set(a['allowed_tools']) <= set(b['allowed_tools']), a['id'])
        real = {t['name'] for t in wi.calculator_tools('calculators_whatif')} | {hadv.ASK_ADVISOR_TOOL['name']}
        self.assertEqual(set(hmg.EXTRA_TOOLS), real)
        extra = {t for d in v2 for t in d['allowed_tools']} - set(hmg.WORLD_TOOLS)
        self.assertTrue(extra and extra <= real, extra)
        self.assertIn('ask_advisor', next(d for d in v2 if d['id'] == 'recovery_purchase')['allowed_tools'])
        self.assertIn('ask_advisor', next(d for d in v2 if d['id'] == 'recovery_purchase')['question'])

    def test_only_the_stepwise_profile_uses_version_2(self):
        self.assertEqual(hprof.decisions_path_for('full_v4_v9').name, 'decisions_s01_v2.json')
        self.assertEqual(hprof.decisions_path_for('full_v3_v9').name, 'decisions_s01.json')

    def test_an_offered_tool_is_counted_as_in_decision_not_off_decision(self):
        fixture, sess, builder, ep, summary = run_episode('s07-sudden-5d')
        self.assertEqual(summary['off_decision_calls'], 0)
        ev = toolcall_events(w.WorldSessionV8(fixture), [('read_state', {})]) + [{'type': 'tool_execution_start', 'toolName': hmg.TOOL_PREFIX + 'ask_advisor', 'args': {}}]
        self.assertIn('ask_advisor', hmg.called_tools(ev))


class Pacing(unittest.TestCase):
    def check_plan_first(self, fixture, sess, summary):
        first, second = sess.prompts[0], sess.prompts[1]
        self.assertIn('write a short plan', first)
        self.assertTrue(has_opening(first))                             # the first observation rides on the first message, once
        self.assertEqual(sum(has_opening(p) for p in sess.prompts), 1)
        self.assertRegex(second, r'^Decision "')
        self.assertEqual(summary['plans'][0], {'day': 1, 'kept': True})        # the plan is written on day 1, before anything is played
        self.assertTrue(summary['stepwise'])

    def test_every_fixture_plans_first_then_plays_one_decision_at_a_time_and_the_checker_and_replay_accept_it(self):
        for fid in FIXTURE_IDS:
            with self.subTest(fixture=fid), tempfile.TemporaryDirectory() as d:
                fixture, sess, builder, ep, summary = run_episode(fid, out_dir=d)
                run_checks(self, fixture, sess, builder, summary)
                self.check_plan_first(fixture, sess, summary)
                self.assertEqual(summary['asked_by_decision']['advance'], fixture['horizon_days'])
                self.assertEqual(summary['off_decision_calls'], 0)
                epj = json.loads((Path(d) / w.EPISODE).read_text())
                r = verify_run(fixture['scenario'], epj['history'], epj['transcript'], horizon_days=fixture['horizon_days'], scorecard=epj['scorecard'])
                self.assertTrue(r.feasible, (fid, r.codes()))
                ok, diffs = replay_v8(epj['transcript'], factory(fixture))
                self.assertTrue(ok, diffs)

    def test_with_the_plan_off_the_first_decision_carries_the_first_observation(self):
        fixture, sess, builder, ep, summary = run_episode('s07-sudden-5d', switches=dict(ON, stepwise='on'))
        self.assertTrue(has_opening(sess.prompts[0]) and 'Decision "' in sess.prompts[0])
        self.assertEqual(sum(has_opening(p) for p in sess.prompts), 1)
        self.assertEqual(summary['plans'], [])
        self.assertEqual(summary['stop'], 'complete')

    def test_without_the_switch_the_old_order_is_kept_the_whole_game_message_first_and_the_plan_after_it(self):
        old = dict(STEP)
        old.pop('stepwise')
        fixture = w.fixture_by_id('s07-sudden-5d')
        sess = Fake(fixture, sensible)
        builder = hx.ContextBuilder(switches_for_builder(old), fixture_id='s07-sudden-5d')
        builder.observe(w.WorldSessionV8(fixture).initial_observation())
        summary = hmg.ManagedEpisode(sess, builder, old, first_prompt='The plant is open. First observation:\n' + json.dumps(builder.record.initial_observation())).run()
        self.assertTrue(sess.prompts[0].startswith('The plant is open'))
        self.assertIn('write a short plan', sess.prompts[1])
        self.assertFalse(summary['stepwise'])

    def test_a_plan_with_a_leak_is_dropped_and_the_game_still_runs_stepwise(self):
        fixture = w.fixture_by_id('s07-sudden-5d')
        sess = Fake(fixture, sensible, plan_text='The fixture is s07-sudden-5d, watch it.')
        fixture, sess, builder, ep, summary = run_episode('s07-sudden-5d', session=sess)
        self.assertEqual(summary['plans'], [{'day': 1, 'kept': False}])
        self.assertEqual(summary['stop'], 'complete')
        self.assertNotIn('s07-sudden-5d', ' '.join(sess.prompts[1:]).replace('The fixture is s07-sudden-5d', ''))

    @given(st.sampled_from(FIXTURE_IDS), st.data())
    @SLOW
    def test_random_policies_never_act_outside_a_decision_and_the_plan_is_always_first(self, fid, data):
        """A model that does random things inside each decision still cannot play ahead: every call is inside a decision prompt and the record
        matches the world at the end."""
        def policy(did, world):
            v = view_of(world)
            if did == 'advance':
                return [('advance_day', {})]
            calls = []
            if did == 'production_release' and data.draw(st.booleans()):
                calls.append(('release_production', {'quantity': data.draw(st.integers(1, 9))}))
            if did == 'recovery_purchase' and data.draw(st.booleans()):
                calls.append(('commit_recovery', {'choice': data.draw(st.sampled_from(['expedite', 'alternate'])), 'quantity': data.draw(st.integers(1, 9))}))
            if data.draw(st.booleans()):
                calls.append(('read_state', {}))
            return calls
        fixture, sess, builder, ep, summary = run_episode(fid, policy=policy)
        self.assertEqual(summary['stop'], 'complete', summary)
        self.assertTrue(builder.record.matches(view_of(sess.world)))
        self.check_plan_first(fixture, sess, summary)
        self.assertEqual(summary['asked_by_decision']['advance'], fixture['horizon_days'])
        for text in sess.prompts:
            self.assertEqual(hx.scan_package(text, fixture['fixture_id']), [])

    def test_a_model_that_never_advances_still_stops_cleanly_in_stepwise_mode(self):
        fixture, sess, builder, ep, summary = run_episode('s07-sudden-5d', policy=lambda did, world: [])
        self.assertTrue(summary['stop'].startswith('stalled'), summary)


class EndsWhenTheGameEnds(unittest.TestCase):
    def test_complete_is_recognised_only_from_a_tool_result_clock(self):
        done = [{'type': 'message_end', 'message': {'role': 'toolResult', 'content': [{'type': 'text', 'text': '{"observation": {"clock": {"phase": "complete"}}}'}]}}]
        self.assertTrue(hmg.episode_complete(done))
        mid = [{'type': 'message_end', 'message': {'role': 'toolResult', 'content': [{'type': 'text', 'text': '{"observation": {"clock": {"phase": "action"}}}'}]}}]
        self.assertFalse(hmg.episode_complete(mid))
        talk = say('the phase is "complete" soon')                  # a model's own words are not the world's clock
        talk[0]['message']['content'][0]['text'] = '"phase": "complete"'
        self.assertFalse(hmg.episode_complete(talk))

    @given(st.lists(st.one_of(st.none(), st.integers(), st.text(max_size=20), st.dictionaries(st.text(max_size=6), st.one_of(st.none(), st.integers(), st.text(max_size=12), st.lists(st.integers(), max_size=3)), max_size=4)), max_size=8))
    @settings(max_examples=120, deadline=None, suppress_health_check=list(HealthCheck))
    def test_fuzz_odd_events_never_raise(self, events):
        events = [e for e in events if isinstance(e, dict)]
        self.assertIn(hmg.episode_complete(events), (True, False))


@need_pi
class ThroughPi(unittest.TestCase):
    """Real stock Pi, the real S01 world over MCP, a stand-in model at the network edge."""

    def serve(self, answer):
        edge = Edge(answer)
        shim = hm.ModelShim(hm.Plan([{'id': 'vendor/model-a:free', 'provider': 'openrouter'}], max_output_tokens=hmg.STEPWISE_MAX_TOKENS), {'openrouter': edge},
                            keys={'openrouter': 'real-key-held-by-python'}, min_interval=0, sleep=lambda s: None, ledger_dir=tempfile.mkdtemp())
        return edge, shim

    @staticmethod
    def last_text(req):
        last = json.loads(req['body'])['messages'][-1]
        return last['content'] if isinstance(last['content'], str) else ''.join(c.get('text', '') for c in last['content'])

    def test_a_plain_pi_prompt_ends_at_the_final_advance_and_sends_no_request_after_the_game(self):
        """The model keeps calling tools whatever it sees (it never replies 'done'). Before this change Pi would keep sending requests after the
        game was over, as in row 40 of the benchmark."""
        fid = 's07-sudden-5d'
        fixture = w.fixture_by_id(fid)
        base = hmg.validate_stage4({})[1]

        def answer(req, n):
            return reply(calls=[{'id': 'a%d' % n, 'type': 'function', 'function': {'name': hmg.TOOL_PREFIX + 'advance_day', 'arguments': '{}'}}],
                         usage={'prompt_tokens': 5, 'completion_tokens': 1})
        edge, shim = self.serve(answer)
        with tempfile.TemporaryDirectory() as root, hm.ShimServer(shim) as front:
            with pr.PiRpcSession(base_url=front.base_url, model_id='vendor/model-a:free', workdir=str(Path(root) / 'w'), api_key=front.token, guard=front,
                                 mcp_command=sys.executable, mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=base, timeout=90,
                                 mcp_args=hc.world_server_args(base, fid, Path(root) / 'world'), stop_when=hmg.episode_complete) as s:
                s.prompt('The plant is open. Play.')
                self.assertEqual(len(s.stopped_early), 1)
            # one request per advance. Pi may already have sent the next request when the harness sees the game end (a race the harness cannot
            # close from outside Pi), so at most ONE request follows the last advance; without stop_when the loop ran until the request cap
            self.assertIn(len(edge.requests), (fixture['horizon_days'], fixture['horizon_days'] + 1))
            epj = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(fixture['scenario'], epj['history'], epj['transcript'], horizon_days=fixture['horizon_days'], scorecard=epj['scorecard'])
            self.assertTrue(r.feasible, r.codes())

    def test_a_stepwise_episode_through_pi_asks_for_the_plan_first_and_acts_only_inside_decisions(self):
        fid = 's07-sudden-5d'
        fixture = w.fixture_by_id(fid)
        sw = dict(STEP)
        base = hmg.validate_stage4(sw)[1]
        seen = {'advance_asked': 0}

        def answer(req, n):
            usage = {'prompt_tokens': 5, 'completion_tokens': 1}
            body = json.loads(req['body'])
            last = body['messages'][-1]
            text = self.last_text(req)
            if last['role'] == 'user' and 'write a short plan' in text:
                return reply(content='Watch the supplier delay and protect the key order.', usage=usage)
            if last['role'] == 'user' and 'Decision "advance"' in text:
                seen['advance_asked'] += 1
                return reply(calls=[{'id': 'a%d' % n, 'type': 'function', 'function': {'name': hmg.TOOL_PREFIX + 'advance_day', 'arguments': '{}'}}], usage=usage)
            return reply(content='done', usage=usage)
        edge, shim = self.serve(answer)
        with tempfile.TemporaryDirectory() as root, hm.ShimServer(shim) as front:
            builder = hx.ContextBuilder(base, fixture_id=fid)
            builder.observe(w.WorldSessionV8(fixture).initial_observation())
            with pr.PiRpcSession(base_url=front.base_url, model_id='vendor/model-a:free', workdir=str(Path(root) / 'w'), api_key=front.token, guard=front,
                                 mcp_command=sys.executable, mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=base, timeout=90, max_tokens=hmg.STEPWISE_MAX_TOKENS,
                                 system_suffix=hmg.STEPWISE_TEMPLATES['system_suffix'], stop_when=hmg.episode_complete,
                                 mcp_args=hc.world_server_args(base, fid, Path(root) / 'world')) as s:
                summary = hmg.ManagedEpisode(s, builder, sw, log_path=Path(root) / 'decisions.jsonl').run()
            first = json.loads(edge.requests[0]['body'])
            self.assertIn('HOW THIS RUN IS PACED', first['messages'][0]['content'])                    # the system prompt carries the suffix
            self.assertIn('write a short plan', self.last_text(edge.requests[0]))                       # the first thing the model is asked is the plan
            self.assertTrue(has_opening(self.last_text(edge.requests[0])))
            self.assertLessEqual(first.get('max_tokens', first.get('max_completion_tokens', 0)), hmg.STEPWISE_MAX_TOKENS)
            self.assertEqual(summary['stop'], 'complete', summary)
            self.assertEqual(seen['advance_asked'], fixture['horizon_days'])
            self.assertEqual(summary['plans'][0], {'day': 1, 'kept': True})
            epj = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(fixture['scenario'], epj['history'], epj['transcript'], horizon_days=fixture['horizon_days'], scorecard=epj['scorecard'])
            self.assertTrue(r.feasible, r.codes())
            ok, diffs = replay_v8(epj['transcript'], factory(fixture))
            self.assertTrue(ok, diffs)
            for req in edge.requests:
                self.assertEqual(hx.scan_package(req['body'] if isinstance(req['body'], str) else req['body'].decode(), fid), [])


if __name__ == '__main__':
    unittest.main()
