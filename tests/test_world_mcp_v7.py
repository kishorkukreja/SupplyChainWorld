"""Issue #101: the S01 v0.7 world served over MCP. Property, fuzz, no-leak and checker tests (no Pi, no Node needed).

The kill-and-resume test against real Pi is in test_world_mcp_v7_pi.py.
"""
import io
import json
import tempfile
import unittest
from copy import deepcopy

from hypothesis import example, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import world_mcp_v7 as w
from supplychainworld.agent_runner_v7 import ViewTracker, replay_v7
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import check_observations_for_leaks, verify_run
from supplychainworld.eval19_v5 import HIDDEN_KEYS

FIXTURE = w.fixture_by_id('s07-sudden-5d')
TOOLS = ['read_state', 'read_recovery_offers', 'read_scorecard', 'commit_recovery', 'release_production', 'advance_day']

ids = st.sampled_from(['a1', 'a2', 'a3', 'a4'])
calls = st.one_of(
    st.just(('read_state', {})), st.just(('read_state', {'section': 'rules'})), st.just(('read_recovery_offers', {})),
    st.just(('read_scorecard', {})), st.just(('advance_day', {})),
    st.builds(lambda q: ('release_production', {'quantity': q}), st.integers(-2, 12)),
    st.builds(lambda c, q, i: ('commit_recovery', {'choice': c, 'quantity': q, 'action_id': i}),
              st.sampled_from(['expedite', 'alternate']), st.integers(-1, 9), ids),
    st.builds(lambda c, q: ('commit_recovery', {'choice': c, 'quantity': q}),
              st.sampled_from(['expedite', 'alternate']), st.integers(1, 5)))


def drop_repeats(seq):
    """The unduplicated sequence: a keyed commit whose id was used before is dropped."""
    seen, out = set(), []
    for tool, args in seq:
        aid = args.get('action_id') if tool == 'commit_recovery' else None
        if isinstance(aid, str):
            if aid in seen:
                continue
            seen.add(aid)
        out.append((tool, args))
    return out


def run(seq, d=None, crashes=()):
    s = w.WorldSession(FIXTURE, d)
    replies = []
    for i, (tool, args) in enumerate(seq):
        if i in crashes and d:
            s = w.WorldSession(FIXTURE, d)       # the server died; it is rebuilt from the journal
        replies.append(s.call(tool, args))
    return s, replies


class RepeatSafety(unittest.TestCase):
    @settings(max_examples=60)
    @given(st.lists(calls, max_size=25), st.lists(st.integers(0, 60), max_size=4), st.data())
    def test_duplicates_and_crashes_leave_the_world_as_the_unduplicated_run(self, base, crashes, data):
        # insert repeats of earlier keyed commits at random places
        keyed = [c for c in base if c[0] == 'commit_recovery' and 'action_id' in c[1]]
        seq = list(base)
        for _ in range(data.draw(st.integers(0, 4))):
            if keyed:
                seq.insert(data.draw(st.integers(0, len(seq))), data.draw(st.sampled_from(keyed)))
        clean_seq = drop_repeats(seq)
        clean, _ = run(clean_seq)
        with tempfile.TemporaryDirectory() as d:
            dirty, replies = run(seq, d, crashes=set(crashes))
            self.assertEqual(dirty.episode(), clean.episode())
            # a repeat returns the first answer
            first = {}
            for (tool, args), text in zip(seq, replies):
                aid = args.get('action_id') if tool == 'commit_recovery' else None
                if isinstance(aid, str):
                    self.assertEqual(first.setdefault(aid, text), text)
            # and the journal alone rebuilds the same world
            self.assertEqual(w.WorldSession(FIXTURE, d).episode(), clean.episode())

    def test_each_commit_id_is_applied_once(self):
        s = w.WorldSession(FIXTURE)
        for _ in range(3):
            s.call('commit_recovery', {'choice': 'expedite', 'quantity': 3, 'action_id': 'x1'})
        applied = [a for a in s.transcript()['attempts'] if a['action_id'] == 'x1']
        self.assertEqual(len(applied), 1)
        self.assertEqual(s.duplicates, 2)

    def test_pinned_gap_calls_without_an_id_are_not_repeat_safe(self):
        # documented in docs/harness-stage1.md: advance_day cannot be told from a deliberate second advance
        s = w.WorldSession(FIXTURE)
        s.call('advance_day', {})
        s.call('advance_day', {})
        self.assertEqual(s.transcript()['final_state']['day'], 3)


class CheckerAndReplay(unittest.TestCase):
    @settings(max_examples=40)
    @given(st.lists(calls, max_size=40))
    def test_the_independent_checker_and_replay_accept_every_run(self, seq):
        s, _ = run(seq + [('advance_day', {})] * 12)
        e = s.episode()
        r = verify_run(FIXTURE['scenario'], e['history'], e['transcript'], horizon_days=FIXTURE['horizon_days'],
                       scorecard=e['scorecard'])
        self.assertTrue(r.feasible, r.codes())
        ok, diffs = replay_v7(e['transcript'], factory(FIXTURE))
        self.assertTrue(ok, diffs)

    def test_a_tampered_record_is_rejected(self):
        s, _ = run([('commit_recovery', {'choice': 'expedite', 'quantity': 4, 'action_id': 'a1'})] + [('advance_day', {})] * 6)
        e = s.episode()
        card = deepcopy(e['scorecard'])
        card['cost']['net_cost'] += 17
        r = verify_run(FIXTURE['scenario'], e['history'], e['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=card)
        self.assertFalse(r.feasible)


class Fuzz(unittest.TestCase):
    junk = st.recursive(st.none() | st.booleans() | st.integers() | st.text(max_size=12),
                        lambda k: st.lists(k, max_size=3) | st.dictionaries(st.text(max_size=8), k, max_size=3), max_leaves=6)

    @staticmethod
    def without_own_tool_name(text, tool):
        """The server repeats the caller's own tool name in last_outcome.tool. That is an echo of what the caller typed, not a
        leak, so only that one string in that one field is cut out before the scan (issue #164)."""
        reply = json.loads(text)
        outcome = (reply.get('observation') or {}).get('last_outcome')
        if isinstance(outcome, dict) and outcome.get('tool') == tool:
            outcome['tool'] = ''
        return json.dumps(reply)

    @settings(max_examples=120)
    @example('notice_day', None)      # saved failing example from CI run 53065010618: the caller's own junk name is echoed back
    @example('oracle', None)
    @given(st.one_of(st.sampled_from(TOOLS), st.text(max_size=12)), junk)
    def test_junk_calls_are_refused_cleanly_and_change_nothing(self, tool, args):
        s = w.WorldSession(FIXTURE)
        before = s.world.snapshot()
        text = s.call(tool, args)
        reply = json.loads(text)
        if not reply['accepted']:
            self.assertEqual(s.world.snapshot(), before)
        self.assertFalse([k for k in HIDDEN_KEYS if k in self.without_own_tool_name(text, tool)])

    def test_a_junk_name_that_is_a_hidden_key_is_only_an_echo_and_the_world_does_not_move(self):
        for name in HIDDEN_KEYS:
            s = w.WorldSession(FIXTURE)
            before = s.world.snapshot()
            text = s.call(name, None)
            reply = json.loads(text)
            self.assertFalse(reply['accepted'])
            self.assertEqual(reply['observation']['last_outcome']['tool'], name)
            self.assertEqual(s.world.snapshot(), before)
            self.assertFalse([k for k in HIDDEN_KEYS if k in self.without_own_tool_name(text, name)])

    def test_the_scan_still_catches_a_planted_real_leak(self):
        s = w.WorldSession(FIXTURE)
        text = json.loads(s.call('read_state', {}))
        text['observation']['state'] = {'notice_day': 3}
        planted = json.dumps(text)
        self.assertEqual([k for k in HIDDEN_KEYS if k in self.without_own_tool_name(planted, 'notice_day')], ['notice_day'])
        # a hidden value planted in another field of the echo is not masked either
        s2 = w.WorldSession(FIXTURE)
        echoed = json.loads(s2.call('notice_day', None))
        echoed['observation']['last_outcome']['reason'] = 'the oracle says wait'
        self.assertIn('oracle', [k for k in HIDDEN_KEYS if k in self.without_own_tool_name(json.dumps(echoed), 'notice_day')])

    def test_oversized_and_odd_arguments(self):
        s = w.WorldSession(FIXTURE)
        for args in ({'quantity': 10 ** 30}, {'quantity': 'x' * 100000}, {'choice': '\u2028' * 50}, {'quantity': float('nan')},
                     {'section': '../private'}, {'delay_outcome': 1}):
            for tool in TOOLS:
                json.loads(s.call(tool, args))

    def test_the_rpc_loop_survives_malformed_lines(self):
        lines = ['not json', '[]', '{}', '{"jsonrpc":"2.0","id":1,"method":"nope"}',
                 '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"bash","arguments":{}}}',
                 '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":null}',
                 '{"jsonrpc":"2.0","id":4,"method":"tools/list"}']
        out = io.StringIO()
        w.serve(w.WorldSession(FIXTURE), io.StringIO('\n'.join(lines) + '\n'), out)
        replies = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual([r['id'] for r in replies], [1, 2, 3, 4])
        self.assertEqual([t['name'] for t in replies[3]['result']['tools']], TOOLS)


class NoLeak(unittest.TestCase):
    @settings(max_examples=40)
    @given(st.lists(calls, max_size=30))
    def test_nothing_the_model_is_shown_carries_hidden_state(self, seq):
        s = w.WorldSession(FIXTURE)
        tracker, views = ViewTracker(), []
        first = s.initial_observation()
        views.append(tracker.update(first))
        for tool, args in seq + [('advance_day', {})] * 6:
            repeats = s.duplicates
            text = s.call(tool, args)
            self.assertFalse([k for k in HIDDEN_KEYS if k in text], text[:200])
            reply = json.loads(text)
            if 'observation' in reply and s.duplicates == repeats:   # a repeat re-sends an old observation by design
                views.append(tracker.update(reply['observation']))
        self.assertEqual(check_observations_for_leaks(FIXTURE['scenario'], views), [])

    def test_the_first_observation_is_the_full_view_without_hidden_keys(self):
        text = json.dumps(w.WorldSession(FIXTURE).initial_observation())
        self.assertFalse([k for k in HIDDEN_KEYS if k in text])


if __name__ == '__main__':
    unittest.main()
