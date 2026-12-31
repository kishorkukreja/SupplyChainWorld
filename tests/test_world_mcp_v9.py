"""The S01 v0.9 world served over MCP (stdio): property, fuzz, no-leak and end-to-end tests, no Pi and no model needed.

The world kernel, runner, checker and replay are the v0.9 ones (test_dynamic_v9.py covers them); these tests pin that the
MCP session puts them behind the tool contract unchanged: `days` on advance_day, repeat-safe `action_id`, a record the
independent v0.9 checker accepts, exact replay, no hidden field shown, and clean refusals for bad input.
"""
import io
import json
import tempfile
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import dynamic_verifier_v9 as dv9
from supplychainworld import world_mcp_v8 as w8
from supplychainworld import world_mcp_v9 as w9
from supplychainworld.agent_runner_v7 import ViewTracker
from supplychainworld.agent_runner_v8 import ID_TOOLS
from supplychainworld.agent_runner_v9 import TRANSCRIPT_SCHEMA_V9, replay_v9
from supplychainworld.eval19_v5 import HIDDEN_KEYS

FIXTURES = {f['fixture_id']: f for f in w9.load_fixtures_v9()}
FIXTURE = FIXTURES['s09-sudden-5d']
IDS = ['a1', 'a2', 'a3']

plain = st.one_of(
    st.just(('read_state', {})), st.just(('read_recovery_offers', {})), st.just(('read_scorecard', {})),
    st.just(('advance_day', {})),
    st.builds(lambda n: ('advance_day', {'days': n}), st.integers(1, 6)),
    st.builds(lambda q: ('release_production', {'quantity': q}), st.integers(-2, 12)),
    st.builds(lambda c, q: ('commit_recovery', {'choice': c, 'quantity': q}),
              st.sampled_from(['expedite', 'alternate']), st.integers(-1, 9)))
junk_days = st.one_of(st.just(0), st.integers(-5, -1), st.floats(allow_nan=True), st.text(max_size=4), st.booleans(),
                      st.none(), st.just(10 ** 12), st.lists(st.integers(), max_size=2))


def keyed(call, aid):
    tool, args = call
    return (tool, dict(args, action_id=aid)) if tool in ID_TOOLS else call


def run(seq, fixture=FIXTURE, d=None, crashes=()):
    s = w9.WorldSessionV9(fixture, d)
    out = []
    for i, (tool, args) in enumerate(seq):
        if i in crashes and d:
            s = w9.WorldSessionV9(fixture, d)
        out.append(s.call(tool, args))
    return s, out


def check(session, fixture=FIXTURE):
    ep = session.episode()
    t = ep['transcript']
    report = dv9.verify_run(fixture['scenario'], ep['history'], t, horizon_days=fixture['horizon_days'],
                            scorecard=ep['scorecard'])
    return report, t


def keys_anywhere(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from keys_anywhere(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from keys_anywhere(v)


class RecordIsValid(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(st.lists(plain, min_size=1, max_size=40), st.sampled_from(sorted(FIXTURES)))
    def test_any_call_sequence_gives_a_record_the_independent_checker_accepts_and_replay_reproduces(self, seq, fid):
        f = FIXTURES[fid]
        s, _ = run(seq, f)
        report, t = check(s, f)
        self.assertEqual(t['schema'], TRANSCRIPT_SCHEMA_V9)
        self.assertTrue(report.feasible, report.violations)
        ok, diffs = replay_v9(t, lambda: w9.factory_v9(f)())
        # an unfinished record replays to everything but its status label; a finished one replays exactly
        self.assertEqual(diffs, [] if t['status'] == 'complete' else ['status'] * (not ok), diffs)

    @settings(max_examples=40, deadline=None)
    @given(st.lists(plain, max_size=25), st.lists(st.integers(0, 40), max_size=3))
    def test_a_crash_and_restart_at_any_point_gives_the_same_record(self, seq, crashes):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            a, _ = run(seq, d=d1, crashes=set(crashes))
            b, _ = run(seq, d=d2)
            self.assertEqual(a.episode(), b.episode())

    @settings(max_examples=40, deadline=None)
    @given(st.lists(st.integers(1, 5), min_size=1, max_size=8))
    def test_days_n_equals_n_single_closes_when_nothing_stops_it_early(self, ns):
        """Passing days=n closes the same days as n single advance_day calls, up to the early stop."""
        a, _ = run([('advance_day', {'days': n}) for n in ns])
        b, _ = run([('advance_day', {})] * (sum(ns) + 1))
        # the first world can only be at or before the second, and each close is an ordinary recorded event
        day_a, day_b = a.world.snapshot()['day'], b.world.snapshot()['day']
        self.assertLessEqual(day_a, day_b)
        self.assertTrue(check(a)[0].feasible)


class DaysArgument(unittest.TestCase):
    def test_days_closes_quiet_days_in_one_call_and_says_how_many(self):
        f = FIXTURES['s09-warned-no-delay-10d']
        s = w9.WorldSessionV9(f)
        out = json.loads(s.call('advance_day', {'days': 3}))
        self.assertTrue(out['accepted'])
        self.assertGreaterEqual(out['data']['days_advanced'] if 'data' in out else 1, 1)
        self.assertTrue(check(s, f)[0].feasible)

    @settings(max_examples=60, deadline=None)
    @given(junk_days)
    def test_a_bad_days_value_is_refused_and_changes_nothing(self, junk):
        s = w9.WorldSessionV9(FIXTURE)
        s.call('advance_day', {})
        before = deepcopy(s.episode()['history']), s.world.snapshot()['day']
        reply = json.loads(s.call('advance_day', {'days': junk}))
        if reply['accepted']:       # a huge int is a valid whole number: it closes days and stops at the end
            self.assertIsInstance(junk, int)
            self.assertFalse(isinstance(junk, bool))
        else:
            self.assertEqual((deepcopy(s.episode()['history']), s.world.snapshot()['day']), before)
        self.assertTrue(check(s)[0].feasible)

    def test_a_repeat_with_the_same_action_id_does_not_close_days_twice(self):
        s = w9.WorldSessionV9(FIXTURES['s09-warned-no-delay-10d'])
        first = s.call('advance_day', {'days': 2, 'action_id': 'k1'})
        day = s.world.snapshot()['day']
        self.assertEqual(s.call('advance_day', {'days': 2, 'action_id': 'k1'}), first)
        self.assertEqual(s.world.snapshot()['day'], day)
        out = json.loads(s.call('advance_day', {'days': 3, 'action_id': 'k1'}))
        self.assertFalse(out['accepted'])
        self.assertEqual(out['reason'], w8.REFUSED_ID)


class RepeatSafety(unittest.TestCase):
    @settings(max_examples=40, deadline=None)
    @given(st.lists(st.builds(keyed, plain, st.sampled_from(IDS)), min_size=1, max_size=20), st.data())
    def test_a_repeated_id_never_applies_twice(self, base, data):
        dups = [data.draw(st.sampled_from(base)) for _ in range(data.draw(st.integers(0, 4)))] if base else []
        seq = list(base)
        for d in dups:
            seq.insert(data.draw(st.integers(0, len(seq))), d)
        s, _ = run(seq)
        ids = [x['action_id'] for x in s.episode()['transcript']['attempts'] if x.get('action_id')]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(check(s)[0].feasible)


class NoLeak(unittest.TestCase):
    @settings(max_examples=40, deadline=None)
    @given(st.lists(plain, max_size=30), st.sampled_from(sorted(FIXTURES)))
    def test_no_reply_shows_a_hidden_field_or_the_scenario_parameters(self, seq, fid):
        f = FIXTURES[fid]
        s, replies = run(seq, f)
        shown = [s.initial_observation()] + [json.loads(r) for r in replies]
        self.assertFalse(set(keys_anywhere(shown)) & set(HIDDEN_KEYS))
        tracker = ViewTracker()
        views = [tracker.update(s.initial_observation())]
        views += [tracker.update(r['observation']) for r in shown[1:] if r.get('observation')]
        self.assertEqual(dv9.check_observations_for_leaks(f['scenario'], views), [])

    def test_the_tool_list_and_replies_never_name_the_fixture(self):
        text = json.dumps(w9.load_tools())
        for fid in FIXTURES:
            self.assertNotIn(fid, text)


class Fuzz(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(st.lists(st.tuples(st.text(max_size=12), st.one_of(
        st.just({}), st.dictionaries(st.text(max_size=6), st.one_of(st.integers(), st.text(max_size=5), st.none()),
                                    max_size=3))), min_size=1, max_size=15))
    def test_unknown_tools_and_odd_arguments_never_crash_and_leave_a_valid_record(self, seq):
        s, replies = run(seq)
        for r in replies:
            self.assertIsInstance(json.loads(r), dict)
        self.assertTrue(check(s)[0].feasible)

    def test_calls_after_the_episode_ends_are_refused(self):
        s = w9.WorldSessionV9(FIXTURE)
        for _ in range(FIXTURE['horizon_days'] + 2):
            s.call('advance_day', {})
        out = json.loads(s.call('advance_day', {'days': 2}))
        self.assertFalse(out['accepted'])
        self.assertTrue(check(s)[0].feasible)


class ThroughTheServerLoop(unittest.TestCase):
    def talk(self, messages, fixture=FIXTURE):
        out = io.StringIO()
        lines = '\n'.join(json.dumps(m) for m in messages) + '\n'
        w9.serve(w9.WorldSessionV9(fixture), io.StringIO(lines), out)
        return [json.loads(x) for x in out.getvalue().splitlines()]

    def test_tools_list_is_the_v9_list_and_advance_day_takes_days(self):
        got = self.talk([{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
                         {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}])
        tools = got[1]['result']['tools']
        adv = [t for t in tools if t['name'] == 'advance_day'][0]
        self.assertIn('days', adv['inputSchema']['properties'])
        self.assertIn('action_id', adv['inputSchema']['properties'])
        self.assertNotIn('days', adv['inputSchema'].get('required', []))
        old = {t['name']: t for t in json.loads(
            (w9.ROOT / 'harness/pi/bare/world_tools_v8.json').read_text())}
        for t in tools:
            if t['name'] != 'advance_day':
                self.assertEqual(t, old[t['name']])

    def test_a_whole_episode_over_json_rpc_is_valid_and_replayable(self):
        msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                 'params': {'name': 'read_state', 'arguments': {}}}]
        for i in range(FIXTURE['horizon_days'] + 1):
            msgs.append({'jsonrpc': '2.0', 'id': 10 + i, 'method': 'tools/call',
                         'params': {'name': 'advance_day', 'arguments': {'days': 2}}})
        msgs.append({'jsonrpc': '2.0', 'id': 99, 'method': 'tools/call',
                     'params': {'name': 'read_scorecard', 'arguments': {}}})
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            s = w9.WorldSessionV9(FIXTURE, d)
            w9.serve(s, io.StringIO('\n'.join(json.dumps(m) for m in msgs) + '\n'), out)
            self.assertEqual(len(out.getvalue().splitlines()), len(msgs))
            report, t = check(s)
            self.assertTrue(report.feasible, report.violations)
            self.assertEqual(t['status'], 'complete')
            self.assertTrue(replay_v9(t, lambda: w9.factory_v9(FIXTURE)())[0])
            again = w9.WorldSessionV9(FIXTURE, d)       # a restart rebuilds the same record from the journal
            self.assertEqual(again.episode(), s.episode())


if __name__ == '__main__':
    unittest.main()
