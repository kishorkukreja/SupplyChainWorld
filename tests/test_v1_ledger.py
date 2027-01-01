"""The run ledger (spec docs/harness-next-version-spec.md 4.13, acceptance H13). Stand-in models only.

Traceability:
  the chain is whole for any run and any edit, cut or reorder of a line shows ...................... Chain (property)
  the ledger's transitions equal what the live log recorded, turn by turn .......................... TiedToLog (property)
  replaying the ledger's moves on a fresh world reproduces every state_after hash ................. Replay (property)
  model text only ever lands in model_written, capped; control and injection text is harmless ...... Fuzz
  no fixture name in any ledger line (the opaque scenario_id is in the view the model sees, so it may appear) ................................................ NoLeak
  a ledger line that cannot be written stops play .................................................. WriteFails
"""
import json
import tempfile
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import v1_ledger as lg
from supplychainworld import v1_livelog as ll
from supplychainworld import v1_moves as mv
from supplychainworld import v1_turn_loop as tl
from supplychainworld import world_mcp_v9 as w9
from test_v1_turn_loop import DECISIONS, Policy, Scripted, behaviour, CountingPort

PROP = settings(max_examples=8, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
FIXTURES = ['s09-sudden-5d', 's09-warned-delayed-10d', 's09-multitier-cancel-10d']


def run(model, fixture='s09-sudden-5d', ledger_sink=None, **kw):
    out = tempfile.mkdtemp(prefix='scw-ledger-')
    session = w9.WorldSessionV9(w9.fixture_by_id(fixture), out)
    port = CountingPort(session)
    log_sink, lsink = ll.MemorySink(), ledger_sink or ll.MemorySink()
    ledger = lg.LedgerWriter(lsink)
    loop = tl.TurnLoop(model, port, DECISIONS, ll.LogWriter(log_sink), ledger=ledger, **kw)
    summary = loop.run()
    return summary, port, log_sink, lsink, session


class Chain(unittest.TestCase):
    def test_a_run_gives_a_whole_chain_with_goal_start_and_transitions(self):
        _, _, _, lsink, _ = run(Policy())
        self.assertEqual(lg.verify(lsink.lines), [])
        events, _ = lg.parse(lsink.lines)
        self.assertEqual([e['type'] for e in events[:2]], ['goal', 'start_state'])
        self.assertTrue(all(e['type'] == 'transition' for e in events[2:-1]))
        self.assertEqual(events[-1]['type'], 'end')
        self.assertGreater(len(events), 3)

    @classmethod
    def setUpClass(cls):
        cls.base = list(run(Policy())[3].lines)

    @given(st.data())
    @settings(max_examples=60, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
    def test_any_edit_cut_or_reorder_shows(self, data):
        lines = list(self.base)
        self.assertEqual(lg.verify(lines), [])
        kind = data.draw(st.sampled_from(['edit', 'cut', 'swap', 'dup']))
        i = data.draw(st.integers(0, len(lines) - 1))
        if kind == 'edit':
            rec = json.loads(lines[i])
            rec['body'] = dict(rec['body'], injected=1)
            lines[i] = json.dumps(rec, sort_keys=True)
        elif kind == 'cut':
            del lines[i]
        elif kind == 'swap' and len(lines) > 1:
            j = (i + 1) % len(lines)
            lines[i], lines[j] = lines[j], lines[i]
        else:
            lines.insert(i, lines[i])
        self.assertTrue(lg.verify(lines), kind)


class TiedToLog(unittest.TestCase):
    @given(st.lists(behaviour, min_size=1, max_size=8), st.sampled_from(FIXTURES))
    @PROP
    def test_ledger_transitions_equal_the_live_log(self, answers, fixture):
        _, _, log_sink, lsink, _ = run(Scripted(answers), fixture)
        events, _ = lg.parse(lsink.lines)
        got = [(e['body']['day'], e['body']['turn'], e['body']['move'], e['body']['outcome']) for e in events if e['type'] == 'transition']
        self.assertEqual(lg.verify(lsink.lines), [])
        self.assertEqual(got, lg.rebuild_from_livelog(log_sink.lines))


class Replay(unittest.TestCase):
    def test_replaying_the_moves_reproduces_every_state_after_hash(self):
        for fixture in FIXTURES:
            summary, _, _, lsink, _ = run(Policy(), fixture)
            events, _ = lg.parse(lsink.lines)
            fresh = tl.SessionPort(w9.WorldSessionV9(w9.fixture_by_id(fixture), tempfile.mkdtemp(prefix='scw-replay-')))
            self.assertEqual(lg.view_hash(fresh.view()), lg.view_hash(events[1]['body']['view']))
            for e in events[2:-1]:
                b = e['body']
                if b['outcome'] in ('played', 'refused', 'fallback'):
                    move = {'end_day': mv.EndDay(), 'buy': None, 'release': None}.get(b['move'])
                    if b['move'] == 'buy':
                        move = mv.Buy(**b['move_args'])
                    elif b['move'] == 'release':
                        move = mv.Release(**b['move_args'])
                    aid = 'v1-d%s-fb' % b['day'] if b['outcome'] == 'fallback' else 'v1-d%s-t%d' % (b['day'], b['turn'])
                    tool, args = mv.to_world_call(move, aid)
                    fresh.play(tool, args)
                    self.assertEqual(lg.view_hash(fresh.view()), b['state_after_sha256'], (fixture, b['day'], b['turn']))


class Fuzz(unittest.TestCase):
    @given(st.text(max_size=400), st.sampled_from(FIXTURES))
    @PROP
    def test_model_text_lands_only_in_model_written_and_is_capped(self, text, fixture):
        marker = 'ZZINJECT' + text
        model = Scripted([{'move': 'end_day', 'reason': marker[:200]}])
        _, _, _, lsink, _ = run(model, fixture)
        self.assertEqual(lg.verify(lsink.lines), [])
        events, _ = lg.parse(lsink.lines)
        for e in events:
            body = dict(e['body'])
            written = body.pop('model_written', {})
            self.assertNotIn('ZZINJECT', json.dumps(body))
            for v in written.values():
                self.assertLessEqual(len(v), lg.MAX_TEXT)

    def test_many_changes_are_capped(self):
        a = {'x': list(range(500))}
        b = {'x': [i + 1 for i in range(500)]}
        self.assertLessEqual(len(lg.view_diff(a, b)), lg.MAX_CHANGES + 1)


class NoLeak(unittest.TestCase):
    def test_no_fixture_name_in_any_line(self):
        for fixture in FIXTURES:
            _, _, _, lsink, _ = run(Policy(), fixture)
            text = '\n'.join(lsink.lines)
            self.assertNotIn(fixture, text)
            self.assertNotIn('fixture', text)


class WriteFails(unittest.TestCase):
    def test_a_failing_ledger_sink_stops_play(self):
        for n in (0, 1, 2, 5):
            with self.assertRaises(lg.LedgerUnavailable):
                _, port, _, _, _ = run(Policy(), ledger_sink=ll.MemorySink(fail_after=n))
            # (the run raised before finishing; plays already made are at most one past the last written line)


if __name__ == '__main__':
    unittest.main()
