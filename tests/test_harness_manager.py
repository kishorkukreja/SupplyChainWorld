"""Issue #60 (stage 4): manager, plan and skills for the stock Pi harness. No real model call.

Property tests first (random policies against the real S01 world): the manager always closes every day, never asks a decision twice
in a day (advance excepted, and capped), the state record ends equal to the world's own view, the checker and replay accept the
world's record, and with the switches off the configuration hash is exactly Pi bare's. Fuzz: malformed decision lists, skills, plan
text and replies. End to end: whole episodes through the manager against every S01 fixture, then through stock Pi with the stand-in
model server. The model is a policy at the network edge or in a fake session; these tests say nothing about model ability.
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
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v8 import replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_model_shim import Edge, reply
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_IDS = ('s07-sudden-5d', 's07-warned-delayed-10d', 's07-warned-no-delay-10d', 's07-multitier-cancel-10d', 's07-alt-cheaper-10d')
SLOW = settings(max_examples=25, deadline=None, suppress_health_check=list(HealthCheck), derandomize=True)
ON = {'state_record': 'on', 'manager': 'on'}
FULL = dict(ON, plan='start_plus_weekly', skills='on', context_package='v0.8_package', tool_set='v0.8')


def toolcall_events(world, calls):
    """Events in the shape Pi emits for tool calls the world answered."""
    ev = []
    for i, (tool, args) in enumerate(calls):
        text = world.call(tool, args)
        ev.append({'type': 'tool_execution_start', 'toolCallId': 'c%d' % i, 'toolName': hmg.TOOL_PREFIX + tool, 'args': args})
        ev.append({'type': 'message_end', 'message': {'role': 'toolResult', 'content': [{'type': 'text', 'text': text}]}})
    return ev


def say(text):
    return [{'type': 'message_end', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}}]


class FakeSession:
    """Stands in for PiRpcSession: reads the decision id from the prompt and acts through the real world. `policy(decision, view_world)`
    returns a list of (tool, args). Records every prompt."""

    def __init__(self, fixture, policy, plan_text='Watch the delay. Protect the key order.', out_dir=None):
        self.world = w.WorldSessionV8(fixture, out_dir)
        self.policy, self.plan_text = policy, plan_text
        self.prompts = []

    def prompt(self, text):
        self.prompts.append(text)
        m = re.match(r'Decision "([\w ]+)"', text)
        if not m:
            if text.startswith('Before the first action') or text.startswith('It is day'):
                return say(self.plan_text)
            return say('ok')
        did = m.group(1)
        if did.startswith('step '):                                   # the neutral control shows step numbers, in list order
            did = ('check_delay', 'recovery_purchase', 'production_release', 'advance')[int(did[5:]) - 1]
        calls = self.policy(did, self.world)
        return toolcall_events(self.world, calls) + say('done')


def view_of(world):
    return world._runner.view()


def sensible(decision, world):
    v = view_of(world)
    s = v['state']
    if decision == 'advance':
        return [('advance_day', {})]
    if decision == 'production_release':
        q = min(v['rules']['capacity'], s['component_on_hand'], s['open_demand'] - s['finished_on_hand'])
        return [('release_production', {'quantity': q})] if q >= 1 else []
    if decision == 'recovery_purchase':
        offers = v['rules']['recovery_offers']
        a = offers.get('alternate') or {}
        t = a.get('today')
        if t and t.get('max_units', 0) >= 1 and offers['budget_remaining'] >= t['unit_cost']:
            return [('commit_recovery', {'choice': 'alternate', 'quantity': 1})]
    return []


def episode(fixture_id, policy=sensible, switches=ON, out_dir=None, **kw):
    fixture = w.fixture_by_id(fixture_id)
    sess = FakeSession(fixture, policy, out_dir=out_dir)
    builder = hx.ContextBuilder(switches_for_builder(switches), fixture_id=fixture_id)
    builder.observe(w.WorldSessionV8(fixture).initial_observation())
    ep = hmg.ManagedEpisode(sess, builder, switches, **kw)
    return fixture, sess, builder, ep, ep.run()


def switches_for_builder(sw):
    return {k: v for k, v in sw.items() if k not in hmg.STAGE4_SWITCHES}


class Switches(unittest.TestCase):
    def test_everything_off_is_exactly_pi_bare(self):
        self.assertEqual(hmg.build_stage4_config({}), hc.build_config({}))
        self.assertEqual(hc.config_hash(hmg.build_stage4_config({'manager': 'off', 'plan': 'off', 'skills': 'off'})), hc.config_hash(hc.build_config({})))

    def test_each_setting_changes_the_hash_and_names_what_it_covers(self):
        base = hc.config_hash(hmg.build_stage4_config(ON))
        self.assertNotEqual(base, hc.config_hash(hc.build_config({'state_record': 'on'})))
        seen = {base}
        for extra in ({'plan': 'start_only'}, {'plan': 'start_plus_weekly'}, {'skills': 'on'}):
            h = hc.config_hash(hmg.build_stage4_config(dict(ON, **extra)))
            self.assertNotIn(h, seen)
            seen.add(h)
        c = hmg.build_stage4_config(FULL)
        self.assertEqual(set(c['stage4']['skills']), set(hmg.load_skills()))
        self.assertEqual(c['arm'], 'pi_custom')

    def test_refuses_what_is_not_built_or_does_not_make_sense(self):
        for bad in ({'plan': 'start_only'}, {'skills': 'on'}, {'manager': 'on'}):
            with self.assertRaises((hc.NotBuiltYet, ValueError)):
                hmg.build_stage4_config(bad)
        for bad in ({'manager': 'maybe'}, {'plan': 'daily', 'manager': 'on', 'state_record': 'on'}, {'nope': 1}):
            with self.assertRaises(ValueError):
                hmg.validate_stage4(bad)

    def test_a_changed_decision_list_or_skill_changes_the_hash(self):
        with tempfile.TemporaryDirectory() as d:
            data = json.loads(hmg.DEFAULT_DECISIONS.read_text())
            data['decisions'][0]['question'] += ' Also check the day.'
            p = Path(d) / 'd.json'
            p.write_text(json.dumps(data))
            self.assertNotEqual(hc.config_hash(hmg.build_stage4_config(ON, p)), hc.config_hash(hmg.build_stage4_config(ON)))
            sd = Path(d) / 'skills'
            sd.mkdir()
            for f in hmg.SKILLS_DIR.glob('*.md'):
                (sd / f.name).write_text(f.read_text())
            h0 = hc.config_hash(hmg.build_stage4_config(dict(ON, skills='on'), skills_dir=sd))
            (sd / 'delay-handling.md').write_text((sd / 'delay-handling.md').read_text() + '\nExtra line.\n')
            self.assertNotEqual(h0, hc.config_hash(hmg.build_stage4_config(dict(ON, skills='on'), skills_dir=sd)))


class DataFiles(unittest.TestCase):
    def test_shipped_files_load_and_every_slice_is_visible(self):
        d = hmg.load_decisions()
        self.assertEqual([x['id'] for x in d['decisions']][-1], 'advance')
        self.assertIn('PROVISIONAL', d['status'])
        skills = hmg.load_skills()
        self.assertEqual(set(skills), {'delay-handling', 'penalty-rules', 'recovery-method', 'production-method'})
        for x in d['decisions']:
            self.assertTrue(set(x['skills']) <= set(skills))

    def test_the_neutral_control_differs_from_the_real_list_only_in_wording_slice_and_skills(self):
        real = hmg.load_decisions()['decisions']
        ctrl = hmg.load_decisions(hmg.MANAGER_DIR / 'decisions_s01_neutral.json')['decisions']
        self.assertEqual([(d['id'], d['due'], d['allowed_tools']) for d in real], [(d['id'], d['due'], d['allowed_tools']) for d in ctrl])
        self.assertTrue(all(d['skills'] == [] and d['slice'] == ['clock'] for d in ctrl))
        # the model sees a step number and no tool names (both would name the domain), except that the last step closes the day
        self.assertTrue(all(d['label'].startswith('step ') for d in ctrl))
        self.assertTrue(all(d.get('tools_shown') == 'the world tools' for d in ctrl if d['id'] != 'advance'))
        domain = ('order', 'penalty', 'recovery', 'supplier', 'delay', 'expedite', 'alternate', 'production', 'due')
        self.assertFalse(any(w in d['question'].lower() for d in ctrl for w in domain if d['id'] != 'advance'))
        self.assertNotEqual(hc.config_hash(hmg.build_stage4_config(ON, hmg.MANAGER_DIR / 'decisions_s01_neutral.json')), hc.config_hash(hmg.build_stage4_config(ON)))

    def test_a_label_and_tools_shown_replace_the_id_and_tool_names_in_the_prompt(self):
        d = {'id': 'recovery_purchase', 'label': 'step 2', 'tools_shown': 'the world tools', 'question': 'Act.', 'slice': ['clock'],
             'allowed_tools': ['commit_recovery']}
        text = hmg.decision_prompt(d, {'clock': {'current_day': 1, 'horizon_days': 5}})
        self.assertIn('Decision "step 2"', text)
        self.assertNotIn('recovery', text)

    def test_the_neutral_control_runs_a_whole_episode(self):
        for fid in FIXTURE_IDS:
            fixture, sess, builder, ep, summary = episode(fid, decisions_path=hmg.MANAGER_DIR / 'decisions_s01_neutral.json')
            self.assertEqual(summary['stop'], 'complete', fid)

    def test_skills_hold_no_fixture_number_and_no_digit(self):
        numbers = set()

        def walk(o):
            if isinstance(o, dict):
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
            elif isinstance(o, (int, float)) and not isinstance(o, bool):
                numbers.add(o)
        for fid in FIXTURE_IDS:
            walk(w.fixture_by_id(fid))
        self.assertEqual(hmg.skill_problems(hmg.load_skills(), sorted(numbers)), [])

    def test_the_skill_scan_catches_a_digit_and_a_fixture_number(self):
        s = {'x': {'use_when': 'when', 'body': 'Buy 12 units. Order is 150.'}}
        self.assertEqual(len(hmg.skill_problems(s, [12])), 2)

    def test_skills_hold_no_hidden_marker(self):
        text = ' '.join(s['body'] for s in hmg.load_skills().values())
        self.assertEqual(hx.scan_package(text), [])

    @given(st.data())
    @SLOW
    def test_fuzz_malformed_decision_lists_are_refused_cleanly(self, data):
        good = json.loads(hmg.DEFAULT_DECISIONS.read_text())
        bad = json.loads(json.dumps(good))
        kind = data.draw(st.sampled_from(['schema', 'dup', 'fact', 'tool', 'slice', 'noadvance', 'due', 'op', 'empty', 'type']))
        if kind == 'schema':
            bad['schema'] = 'x'
        elif kind == 'dup':
            bad['decisions'][1]['id'] = bad['decisions'][0]['id']
        elif kind == 'fact':
            bad['decisions'][0]['due'] = {'fact': data.draw(st.text(min_size=1, max_size=8).filter(lambda t: t not in hmg.FACTS))}
        elif kind == 'tool':
            bad['decisions'][0]['allowed_tools'] = ['read_hidden_state']
        elif kind == 'slice':
            bad['decisions'][0]['slice'] = ['oracle.answer']
        elif kind == 'noadvance':
            bad['decisions'].pop()
        elif kind == 'due':
            bad['decisions'][0]['due'] = data.draw(st.one_of(st.none(), st.integers(), st.lists(st.integers()), st.just({'all': []}), st.just({'x': 1})))
        elif kind == 'op':
            bad['decisions'][0]['due'] = {'path': 'state.day', 'op': '**', 'value': 1}
        elif kind == 'empty':
            bad['decisions'] = []
        else:
            bad['decisions'] = data.draw(st.one_of(st.none(), st.integers(), st.text()))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'd.json'
            p.write_text(json.dumps(bad))
            with self.assertRaises(hmg.ManagerError):
                hmg.load_decisions(p)

    def test_unreadable_or_non_json_decision_file_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'd.json'
            p.write_text('{not json')
            with self.assertRaises(hmg.ManagerError):
                hmg.load_decisions(p)
            with self.assertRaises(hmg.ManagerError):
                hmg.load_decisions(Path(d) / 'missing.json')

    def test_skill_files_need_front_matter_and_matching_name(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.md').write_text('no front matter')
            with self.assertRaises(hmg.ManagerError):
                hmg.load_skills(d)
            (Path(d) / 'a.md').write_text('---\nname: b\nuse_when: x\n---\nbody')
            with self.assertRaises(hmg.ManagerError):
                hmg.load_skills(d)


def run_checks(tc, fixture, sess, builder, summary):
    world = sess.world
    # the state record, built only from what the model was shown, ends equal to the world's own complete view
    tc.assertTrue(builder.record.matches(view_of(world)))
    runner = world._runner
    tc.assertEqual(summary['stop'], 'complete', summary)
    return runner


class WholeEpisodes(unittest.TestCase):
    def test_every_fixture_completes_with_every_switch_on_and_the_checker_and_replay_accept_it(self):
        for fid in FIXTURE_IDS:
            with self.subTest(fixture=fid):
                fixture, sess, builder, ep, summary = episode(fid, switches=FULL)
                run_checks(self, fixture, sess, builder, summary)
                self.assertEqual(summary['asked_by_decision']['advance'], fixture['horizon_days'])
                self.assertEqual(summary['off_decision_calls'], 0)
                self.assertIsNotNone(summary['plan_hash'])
                self.assertEqual(len([p for p in summary['plans'] if p['kept']]), 1 + (fixture['horizon_days'] - 1) // hmg.PLAN_EVERY_DAYS if fixture['horizon_days'] > hmg.PLAN_EVERY_DAYS else 1)

    def test_the_world_record_is_feasible_and_replays(self):
        for fid in FIXTURE_IDS:
            with tempfile.TemporaryDirectory() as d:
                fixture, sess, builder, ep, summary = episode(fid, switches=FULL, out_dir=d)
                epj = json.loads((Path(d) / w.EPISODE).read_text())
                r = verify_run(fixture['scenario'], epj['history'], epj['transcript'], horizon_days=fixture['horizon_days'], scorecard=epj['scorecard'])
                self.assertTrue(r.feasible, (fid, r.codes()))
                ok, diffs = replay_v8(epj['transcript'], factory(fixture))
                self.assertTrue(ok, diffs)

    def test_each_prompt_is_small_and_leak_free(self):
        fixture, sess, builder, ep, summary = episode('s07-sudden-5d', switches=FULL)
        for text in sess.prompts:
            self.assertEqual(hx.scan_package(text, fixture['fixture_id']), [])
        decision_prompts = [t for t in sess.prompts if t.startswith('Decision')]
        self.assertTrue(decision_prompts)
        self.assertTrue(all(len(t) < 9000 for t in decision_prompts))
        self.assertIn('Notes on method', ' '.join(decision_prompts))
        self.assertIn('Your plan (written on day 1)', ' '.join(decision_prompts))

    def test_off_switches_leave_no_trace_in_the_prompts(self):
        fixture, sess, builder, ep, summary = episode('s07-sudden-5d', switches=ON)
        joined = ' '.join(sess.prompts)
        self.assertNotIn('Notes on method', joined)
        self.assertNotIn('Your plan', joined)
        self.assertEqual(summary['plans'], [])
        self.assertIsNone(summary['plan_hash'])

    def test_the_decision_log_records_every_ask_and_tool_call(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / 'decisions.jsonl'
            fixture, sess, builder, ep, summary = episode('s07-sudden-5d', switches=ON, log_path=log)
            rows = [json.loads(x) for x in log.read_text().splitlines()]
            self.assertEqual(len(rows), len(ep.log))
            self.assertEqual(sum(1 for r in rows if r['decision'] == 'advance'), fixture['horizon_days'])
            for r in rows:
                self.assertIn('prompt_sha256', r)
                self.assertNotIn('text', r)                                 # no model text stored in the decision log

    def test_the_decision_list_is_the_only_thing_that_decides_what_is_asked(self):
        a = episode('s07-warned-delayed-10d')[4]
        b = episode('s07-warned-delayed-10d')[4]
        self.assertEqual(a['asked_by_decision'], b['asked_by_decision'])      # same policy, same asks: the manager is deterministic

    def test_a_plan_with_a_leak_is_dropped_and_not_stored(self):
        fixture = w.fixture_by_id('s07-sudden-5d')
        sess = FakeSession(fixture, sensible, plan_text='The delayed_arrival_day is 5 so wait.')
        builder = hx.ContextBuilder({'state_record': 'on'}, fixture_id=fixture['fixture_id'])
        builder.observe(w.WorldSessionV8(fixture).initial_observation())
        ep = hmg.ManagedEpisode(sess, builder, dict(ON, plan='start_only'))
        summary = ep.run()
        self.assertIsNone(summary['plan_hash'])
        rec = [r for r in ep.log if r['what'] == 'plan'][0]
        self.assertFalse(rec['kept'])
        self.assertNotIn('text', rec)
        self.assertFalse(any('delayed_arrival_day' in t for t in sess.prompts[2:]))

    def test_a_long_plan_is_cut_and_an_empty_plan_is_not_kept(self):
        for text, kept in (('x ' * 5000, True), ('', False)):
            fixture = w.fixture_by_id('s07-sudden-5d')
            sess = FakeSession(fixture, sensible, plan_text=text)
            builder = hx.ContextBuilder({'state_record': 'on'}, fixture_id=fixture['fixture_id'])
            builder.observe(w.WorldSessionV8(fixture).initial_observation())
            ep = hmg.ManagedEpisode(sess, builder, dict(ON, plan='start_only'))
            ep.run()
            rec = [r for r in ep.log if r['what'] == 'plan'][0]
            self.assertEqual(rec['kept'], kept)
            if kept:
                self.assertLessEqual(len(rec['text']), hmg.PLAN_MAX_CHARS)

    def test_the_first_observation_is_required(self):
        fixture = w.fixture_by_id('s07-sudden-5d')
        builder = hx.ContextBuilder({'state_record': 'on'}, fixture_id=fixture['fixture_id'])
        ep = hmg.ManagedEpisode(FakeSession(fixture, sensible), builder, ON)
        with self.assertRaises(hmg.ManagerError):
            ep.run()

    def test_a_model_that_never_advances_stops_the_episode_cleanly(self):
        fixture, sess, builder, ep, summary = episode('s07-sudden-5d', policy=lambda d, wd: [] if d == 'advance' else [])
        self.assertTrue(summary['stop'].startswith('stalled'), summary)
        self.assertEqual(summary['asked_by_decision']['advance'], hmg.MAX_ASKS_PER_DECISION_DAY)

    def test_a_decision_cap_stops_the_episode(self):
        fixture, sess, builder, ep, summary = episode('s07-sudden-5d', max_decisions=2)
        self.assertEqual(summary['stop'], 'decision_cap')

    def test_calls_outside_a_decision_are_counted_not_blocked(self):
        def greedy(decision, world):
            return sensible(decision, world) + ([('read_recovery_offers', {})] if decision == 'production_release' else [])
        fixture, sess, builder, ep, summary = episode('s07-sudden-5d', policy=greedy)
        self.assertGreaterEqual(summary['off_decision_calls'], 0)
        calls = [r for r in ep.log if r['what'] == 'decision' and r['decision'] == 'production_release' and r['tool_calls']]
        self.assertTrue(all('read_recovery_offers' in r['off_decision_calls'] for r in calls))

    def test_a_reply_that_breaks_the_record_stops_the_episode_and_changes_nothing(self):
        fixture = w.fixture_by_id('s07-sudden-5d')

        class Broken(FakeSession):
            def prompt(self, text):
                ev = super().prompt(text)
                if text.startswith('Decision "advance"'):
                    ev = [e for e in ev] + [{'type': 'message_end', 'message': {'role': 'toolResult', 'content': [{'type': 'text', 'text': '{"observation": {"mode": "delta", "step": 99}}'}]}}]
                return ev
        sess = Broken(fixture, sensible)
        builder = hx.ContextBuilder({'state_record': 'on'}, fixture_id=fixture['fixture_id'])
        builder.observe(w.WorldSessionV8(fixture).initial_observation())
        ep = hmg.ManagedEpisode(sess, builder, ON)
        summary = ep.run()
        self.assertTrue(summary['stop'].startswith('record_error'))


class Properties(unittest.TestCase):
    @given(st.data())
    @SLOW
    def test_random_policies_never_break_the_manager_or_the_record(self, data):
        fid = data.draw(st.sampled_from(FIXTURE_IDS))
        tools = [t for t in hmg.WORLD_TOOLS if t != 'read_scorecard']

        def policy(decision, world):
            calls = []
            mode = data.draw(st.sampled_from(['sensible', 'nothing', 'random', 'noadvance']))
            if mode == 'sensible' or (mode == 'noadvance' and decision != 'advance'):
                return sensible(decision, world)
            if mode == 'nothing':
                return [('advance_day', {})] if decision == 'advance' else []
            for _ in range(data.draw(st.integers(0, 3))):
                t = data.draw(st.sampled_from(tools))
                args = {}
                if t == 'commit_recovery':
                    args = {'choice': data.draw(st.sampled_from(['expedite', 'alternate', 'bogus'])), 'quantity': data.draw(st.integers(-2, 12))}
                elif t == 'release_production':
                    args = {'quantity': data.draw(st.integers(-2, 9))}
                calls.append((t, args))
            return calls + ([('advance_day', {})] if decision == 'advance' else [])
        sw = data.draw(st.sampled_from([ON, dict(ON, plan='start_only'), dict(ON, skills='on'), FULL]))
        fixture, sess, builder, ep, summary = episode(fid, policy, sw, max_decisions=6 * w.fixture_by_id(fid)['horizon_days'])
        # whatever the model did, the record equals the world's view, and each day closes at most as many times as it was asked
        self.assertTrue(builder.record.matches(view_of(sess.world)))
        asked = {}
        for r in ep.log:
            if r['what'] == 'decision':
                asked[(r['day'], r['decision'])] = asked.get((r['day'], r['decision']), 0) + 1
        for (day, did), n in asked.items():
            self.assertLessEqual(n, hmg.MAX_ASKS_PER_DECISION_DAY if did == 'advance' else 1)
        self.assertTrue(summary['stop'] in ('complete', 'decision_cap') or summary['stop'].startswith('stalled'), summary['stop'])
        for text in sess.prompts:
            self.assertEqual(hx.scan_package(text, fid), [])

    @given(st.sampled_from(FIXTURE_IDS), st.sampled_from([ON, FULL]))
    @SLOW
    def test_advance_is_asked_once_per_day_when_the_model_acts(self, fid, sw):
        fixture, sess, builder, ep, summary = episode(fid, switches=sw)
        days = [r['day'] for r in ep.log if r['what'] == 'decision' and r['decision'] == 'advance']
        self.assertEqual(days, list(range(1, fixture['horizon_days'] + 1)))

    @given(st.text(max_size=400))
    @SLOW
    def test_fuzz_any_plan_text_is_cut_scanned_and_never_breaks_a_prompt(self, text):
        fixture = w.fixture_by_id('s07-sudden-5d')
        sess = FakeSession(fixture, sensible, plan_text=text)
        builder = hx.ContextBuilder({'state_record': 'on'}, fixture_id=fixture['fixture_id'])
        builder.observe(w.WorldSessionV8(fixture).initial_observation())
        ep = hmg.ManagedEpisode(sess, builder, dict(ON, plan='start_only'))
        summary = ep.run()
        self.assertEqual(summary['stop'], 'complete')
        for t in sess.prompts:
            self.assertEqual(hx.scan_package(t, fixture['fixture_id']), [])

    @given(st.lists(st.dictionaries(st.sampled_from(['type', 'message', 'toolName', 'x']), st.one_of(st.none(), st.integers(), st.text(max_size=10), st.dictionaries(st.text(max_size=3), st.integers(), max_size=2)), max_size=3), max_size=6))
    @SLOW
    def test_fuzz_event_readers_never_raise_on_odd_events(self, events):
        hmg.reply_texts(events)
        hmg.assistant_text(events)
        hmg.called_tools(events)


@need_pi
class ThroughPi(unittest.TestCase):
    """The manager drives a real stock Pi process against the real S01 world over MCP. The model is a mock at the network edge."""

    def test_a_managed_episode_through_pi_is_checked_replayed_and_leak_free(self):
        fid = 's07-sudden-5d'
        fixture = w.fixture_by_id(fid)
        model = 'vendor/model-a:free'
        sw = dict(FULL)
        base = hmg.validate_stage4(sw)[1]
        plan = {'n': 0}

        def answer(req, n):
            usage = {'prompt_tokens': 5, 'completion_tokens': 1}
            body = json.loads(req['body'])
            last = body['messages'][-1]
            text = last['content'] if isinstance(last['content'], str) else ''.join(c.get('text', '') for c in last['content'])
            if last['role'] == 'user' and text.startswith('Decision "advance"'):
                return reply(calls=[{'id': 'a%d' % n, 'type': 'function', 'function': {'name': hmg.TOOL_PREFIX + 'advance_day', 'arguments': '{}'}}], usage=usage)
            if last['role'] == 'user' and text.startswith('Before the first action'):
                return reply(content='Watch the supplier delay and protect the key order.', usage=usage)
            return reply(content='done', usage=usage)
        edge = Edge(answer)
        ledger = tempfile.mkdtemp()
        shim = hm.ModelShim(hm.Plan([{'id': model, 'provider': 'openrouter'}]), {'openrouter': edge}, keys={'openrouter': 'real-key-held-by-python'},
                            min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
        with tempfile.TemporaryDirectory() as root, hm.ShimServer(shim) as front:
            builder = hx.ContextBuilder(base, fixture_id=fid)
            builder.observe(w.WorldSessionV8(fixture).initial_observation())
            with pr.PiRpcSession(base_url=front.base_url, model_id=model, workdir=str(Path(root) / 'w'), api_key=front.token, guard=front,
                                 mcp_command=sys.executable, mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=base, timeout=90,
                                 mcp_args=hc.world_server_args(base, fid, Path(root) / 'world')) as s:
                ep = hmg.ManagedEpisode(s, builder, sw, log_path=Path(root) / 'decisions.jsonl')
                summary = ep.run()
                record = s.run_record()
            self.assertTrue(record['valid'], record.get('invalid_reasons'))
            self.assertEqual(summary['stop'], 'complete', summary)
            self.assertEqual(summary['asked_by_decision']['advance'], fixture['horizon_days'])
            self.assertTrue(summary['plan_hash'])
            epj = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(fixture['scenario'], epj['history'], epj['transcript'], horizon_days=fixture['horizon_days'], scorecard=epj['scorecard'])
            self.assertTrue(r.feasible, r.codes())
            ok, diffs = replay_v8(epj['transcript'], factory(fixture))
            self.assertTrue(ok, diffs)
            for req in edge.requests:
                self.assertEqual(hx.scan_package(req['body'] if isinstance(req['body'], str) else req['body'].decode(), fid), [])


if __name__ == '__main__':
    unittest.main()
