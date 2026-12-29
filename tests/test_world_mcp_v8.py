"""Issue #108: the v0.8 tool contract, an optional action_id on commit_recovery, release_production and advance_day.

Property, fuzz, no-leak and checker tests (no Pi, no Node needed). The kill-and-resume test against real Pi is in
test_world_mcp_v8_pi.py. The world kernel and the checker are the v0.7 ones; these tests pin that.
"""
import io
import json
import tempfile
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import world_mcp_v7 as w7
from supplychainworld import world_mcp_v8 as w8
from supplychainworld.agent_runner_v7 import ViewTracker
from supplychainworld.agent_runner_v8 import ID_TOOLS, TRANSCRIPT_SCHEMA_V8, replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import check_observations_for_leaks, verify_run
from supplychainworld.eval19_v5 import HIDDEN_KEYS

FIXTURE = w8.fixture_by_id('s07-sudden-5d')
IDS = ['a1', 'a2', 'a3', 'a4', 'a5']

plain = st.one_of(
    st.just(('read_state', {})), st.just(('read_state', {'section': 'rules'})), st.just(('read_recovery_offers', {})),
    st.just(('read_scorecard', {})), st.just(('advance_day', {})),
    st.builds(lambda q: ('release_production', {'quantity': q}), st.integers(-2, 12)),
    st.builds(lambda c, q: ('commit_recovery', {'choice': c, 'quantity': q}),
              st.sampled_from(['expedite', 'alternate']), st.integers(-1, 9)))


def keyed(call, aid):
    tool, args = call
    return (tool, dict(args, action_id=aid)) if tool in ID_TOOLS else call


keyed_calls = st.builds(keyed, plain, st.sampled_from(IDS))


def drop_repeats(seq):
    """The unduplicated sequence: a keyed call whose id was used before is dropped (same call or a conflicting one)."""
    seen, out = set(), []
    for tool, args in seq:
        aid = args.get('action_id') if tool in ID_TOOLS else None
        if isinstance(aid, str):
            if aid in seen:
                continue
            seen.add(aid)
        out.append((tool, args))
    return out


def run(cls, seq, d=None, crashes=()):
    s = cls(FIXTURE, d)
    replies = []
    for i, (tool, args) in enumerate(seq):
        if i in crashes and d:
            s = cls(FIXTURE, d)
        replies.append(s.call(tool, args))
    return s, replies


def core(episode):
    """What the checker and the world see, without the schema label and the tool list shown to the model."""
    t = deepcopy(episode['transcript'])
    t.pop('schema', None)
    t.pop('tools', None)
    for key in list(t):
        if 'tool' in key and key != 'attempts':
            t.pop(key, None)
    return {'transcript': t, 'history': episode['history'], 'scorecard': episode['scorecard']}


def strip_tools(obj):
    if isinstance(obj, dict):
        return {k: strip_tools(v) for k, v in obj.items() if k != 'tools'}
    if isinstance(obj, list):
        return [strip_tools(v) for v in obj]
    return obj


class NoIdMeansV07(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(st.lists(plain, max_size=30))
    def test_calls_without_ids_give_the_same_world_and_replies_as_v07(self, seq):
        s7, r7 = run(w7.WorldSession, seq)
        s8, r8 = run(w8.WorldSessionV8, seq)
        self.assertEqual(strip_tools(core(s7.episode())), strip_tools(core(s8.episode())))
        self.assertEqual([strip_tools(json.loads(x)) for x in r7], [strip_tools(json.loads(x)) for x in r8])
        self.assertEqual(s8.duplicates, 0)
        self.assertEqual(s8.conflicts, 0)


class RepeatSafety(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(st.lists(keyed_calls, max_size=25), st.lists(st.integers(0, 60), max_size=4), st.data())
    def test_a_repeated_id_never_applies_twice_across_all_three_tools_and_crashes(self, base, crashes, data):
        dups = [data.draw(st.sampled_from(base)) for _ in range(data.draw(st.integers(0, 6)))] if base else []
        seq = list(base)
        for d in dups:
            seq.insert(data.draw(st.integers(0, len(seq))), d)
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            a, _ = run(w8.WorldSessionV8, seq, d1, set(crashes))
            b, _ = run(w8.WorldSessionV8, drop_repeats(seq), d2)
            self.assertEqual(core(a.episode()), core(b.episode()))
            ids = [x['action_id'] for x in a.episode()['transcript']['attempts'] if x.get('action_id')]
            self.assertEqual(len(ids), len(set(ids)))

    def test_the_same_call_with_the_same_id_returns_the_first_answer(self):
        for tool, args in [('advance_day', {}), ('release_production', {'quantity': 3}),
                           ('commit_recovery', {'choice': 'expedite', 'quantity': 2})]:
            s = w8.WorldSessionV8(FIXTURE)
            first = s.call(tool, dict(args, action_id='k1'))
            n = len(s.episode()['transcript']['attempts'])
            self.assertEqual(s.call(tool, dict(args, action_id='k1')), first)
            self.assertEqual(len(s.episode()['transcript']['attempts']), n)
            self.assertEqual(s.duplicates, 1)

    def test_the_same_id_on_a_different_call_is_refused_and_changes_nothing(self):
        s = w8.WorldSessionV8(FIXTURE)
        s.call('advance_day', {'action_id': 'k1'})
        before = deepcopy(s.episode())
        for tool, args in [('release_production', {'quantity': 2, 'action_id': 'k1'}),
                           ('commit_recovery', {'choice': 'alternate', 'quantity': 1, 'action_id': 'k1'})]:
            out = json.loads(s.call(tool, args))
            self.assertFalse(out['accepted'])
            self.assertEqual(out['reason'], w8.REFUSED_ID)
            self.assertEqual(s.episode(), before)
        self.assertEqual(s.conflicts, 2)

    def test_a_call_without_an_id_is_a_new_call_every_time(self):
        s = w8.WorldSessionV8(FIXTURE)
        day = s.world.snapshot()['day']
        s.call('advance_day', {})
        s.call('advance_day', {})
        self.assertEqual(s.world.snapshot()['day'], day + 2)


class CheckerAndReplay(unittest.TestCase):
    @settings(max_examples=30, deadline=None)
    @given(st.lists(keyed_calls, max_size=30))
    def test_the_v07_checker_and_replay_accept_every_v8_run(self, seq):
        s, _ = run(w8.WorldSessionV8, seq + [('advance_day', {})] * 45)        # run it to the end so replay applies
        ep = s.episode()
        t = ep['transcript']
        self.assertEqual(t['status'], 'complete')
        self.assertEqual(t['schema'], TRANSCRIPT_SCHEMA_V8)
        r = verify_run(FIXTURE['scenario'], ep['history'], t, horizon_days=FIXTURE['horizon_days'],
                       scorecard=ep['scorecard'])
        if t['attempts']:
            self.assertTrue(r.feasible, r.codes())
        else:        # the checker flags an episode with no attempt at all; v0.7 does the same (pinned)
            e7 = w7.WorldSession(FIXTURE).episode()
            r7 = verify_run(FIXTURE['scenario'], e7['history'], e7['transcript'], horizon_days=FIXTURE['horizon_days'],
                            scorecard=e7['scorecard'])
            self.assertEqual(r.codes(), r7.codes())
        ok, diffs = replay_v8(t, factory(FIXTURE))
        self.assertTrue(ok, diffs)

    def test_replay_v8_refuses_another_schema(self):
        s, _ = run(w8.WorldSessionV8, [('advance_day', {})])
        with self.assertRaises(ValueError):
            replay_v8(dict(s.episode()['transcript'], schema='x'), factory(FIXTURE))

    def test_a_tampered_record_is_rejected(self):
        s, _ = run(w8.WorldSessionV8, [('commit_recovery', {'choice': 'expedite', 'quantity': 2, 'action_id': 'k1'}),
                                       ('advance_day', {'action_id': 'k2'}), ('advance_day', {})])
        ep = s.episode()
        t = deepcopy(ep['transcript'])
        t['attempts'][0]['arguments']['quantity'] = 9
        ok, _ = replay_v8(t, factory(FIXTURE))
        self.assertFalse(ok)


weird_ids = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False), st.text(max_size=40),
                      st.just(''), st.just('x' * 5000), st.just('auto-1'), st.lists(st.integers(), max_size=3),
                      st.dictionaries(st.text(max_size=3), st.integers(), max_size=2))


class Fuzz(unittest.TestCase):
    @settings(max_examples=80, deadline=None)
    @given(st.lists(st.tuples(st.sampled_from(sorted(ID_TOOLS) + ['read_state', 'nope']),
                              st.fixed_dictionaries({}, optional={'action_id': weird_ids, 'quantity': st.integers(-5, 99999),
                                                                  'choice': st.text(max_size=8)})), max_size=25))
    def test_odd_ids_and_arguments_never_crash_and_leave_a_checkable_record(self, seq):
        s = w8.WorldSessionV8(FIXTURE)
        for tool, args in seq:
            out = json.loads(s.call(tool, args))
            self.assertIn('accepted', out)
        ep = s.episode()
        r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'],
                       scorecard=ep['scorecard'])
        if ep['transcript']['attempts']:
            self.assertTrue(r.feasible, r.codes())

    def test_no_hidden_state_is_shown_to_the_model(self):
        s = w8.WorldSessionV8(FIXTURE)
        replies = [s.initial_observation()]
        for tool, args in [('read_state', {}), ('advance_day', {'action_id': 'k1'}), ('advance_day', {'action_id': 'k1'}),
                           ('commit_recovery', {'choice': 'expedite', 'quantity': 2, 'action_id': 'k2'}),
                           ('release_production', {'quantity': 3, 'action_id': 'k2'})]:
            replies.append(json.loads(s.call(tool, args)))
        text = json.dumps(replies)
        for key in HIDDEN_KEYS:
            self.assertNotIn('"%s"' % key, text)
        tracker, views = ViewTracker(), []
        views.append(tracker.update(replies[0]))
        for r in replies[1:]:
            if 'observation' in r and r['observation'] is not None and r is not replies[3]:    # replies[3] repeats k1
                views.append(tracker.update(r['observation']))
        self.assertEqual(check_observations_for_leaks(FIXTURE['scenario'], views), [])


class ToolContract(unittest.TestCase):
    def test_the_v8_tool_files_match_their_generator(self):
        import subprocess
        import sys
        from pathlib import Path
        root = Path(hc.ROOT)
        before = {n: (hc.BARE_DIR / n).read_bytes() for n in ('system_prompt_v8.txt', 'world_tools_v8.json')}
        subprocess.run([sys.executable, str(root / 'scripts' / 'generate_harness_bare_v8.py')], check=True,
                       env={'PYTHONPATH': str(root / 'src'), 'PATH': '/usr/bin:/bin'}, cwd=root)
        after = {n: (hc.BARE_DIR / n).read_bytes() for n in before}
        self.assertEqual(before, after)

    def test_the_three_action_tools_take_an_optional_string_id_and_nothing_else_changed(self):
        _, t7 = hc.load_bare_inputs('v0.7')
        _, t8 = hc.load_bare_inputs('v0.8')
        self.assertEqual([t['name'] for t in t7], [t['name'] for t in t8])
        for a, b in zip(t7, t8):
            p8 = b['inputSchema']['properties']
            if b['name'] in ID_TOOLS:
                self.assertEqual(p8['action_id']['type'], 'string')
                self.assertNotIn('action_id', b['inputSchema'].get('required', []))
                rest = {k: v for k, v in p8.items() if k != 'action_id'}
                self.assertEqual(rest, {k: v for k, v in a['inputSchema']['properties'].items() if k != 'action_id'})
            else:
                self.assertEqual(a['inputSchema'], b['inputSchema'])

    def test_the_tool_set_switch_changes_the_config_hash_and_arm(self):
        c7, c8 = hc.build_config({}), hc.build_config({'tool_set': 'v0.8'})
        self.assertEqual(c7['arm'], 'pi_bare')
        self.assertEqual(c8['arm'], 'pi_custom')
        self.assertNotEqual(hc.config_hash(c7), hc.config_hash(c8))
        self.assertNotEqual(c7['system_prompt_sha256'], c8['system_prompt_sha256'])

    def test_the_v8_server_loop_lists_the_chosen_tools(self):
        for tool_set, key in (('v0.7', False), ('v0.8', True)):
            out = io.StringIO()
            lines = '\n'.join(json.dumps(m) for m in [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                 'params': {'name': 'advance_day', 'arguments': {'action_id': 'z'}}}]) + '\n'
            w8.serve(w8.WorldSessionV8(FIXTURE), tool_set, io.StringIO(lines), out)
            listed = json.loads(out.getvalue().splitlines()[0])['result']['tools']
            adv = [t for t in listed if t['name'] == 'advance_day'][0]
            self.assertEqual('action_id' in adv['inputSchema'].get('properties', {}), key)


if __name__ == '__main__':
    unittest.main()
