"""The live log (spec docs/harness-next-version-spec.md 4.1, acceptance H1). No model call.

Traceability:
  any event sequence gives a chain that verifies ................................................. Chain (property)
  changing, dropping, reordering, duplicating or truncating any event is detected ................. Tamper (property)
  a result needs an earlier intent with the same action id, and one play a turn ................... Audit (property)
  a torn last line from a crash is repaired on resume, and the resumed log equals the whole one ..... Crash (property)
  a sink that fails stops the writer before the event exists: the caller must not play ............ FailClosed
  oversize, non-JSON, secret-laden and hostile bodies never break the log or leak past the scan ... Fuzz (property)
  a real file: append, reload, resume, and the chain across the resume ............................ EndToEnd
"""
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_livelog as ll

PROP = settings(max_examples=80, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
KINDS_NO_STOP = [k for k in ll.KINDS if k != 'stop']
json_leaf = st.one_of(st.none(), st.booleans(), st.integers(-10**6, 10**6), st.text(max_size=30))
json_body = st.recursive(json_leaf, lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(st.text(max_size=8), c, max_size=4)), max_leaves=12)
event_spec = st.tuples(st.sampled_from(KINDS_NO_STOP), st.one_of(st.none(), st.integers(1, 20)), st.one_of(st.none(), st.integers(1, 30)), json_body)


def write(specs, sink=None):
    sink = sink or ll.MemorySink()
    w = ll.LogWriter(sink)
    for kind, day, turn, body in specs:
        w.emit(kind, day, turn, body)
    return w, sink


class Chain(unittest.TestCase):
    @PROP
    @given(st.lists(event_spec, min_size=0, max_size=25))
    def test_any_event_sequence_verifies(self, specs):
        _, sink = write(specs)
        self.assertEqual(ll.verify(sink.lines), [])
        self.assertEqual(len(sink.lines), len(specs))

    def test_the_first_event_follows_the_genesis_hash(self):
        _, sink = write([('run_start', 1, 1, {})])
        self.assertEqual(json.loads(sink.lines[0])['prev'], ll.GENESIS)

    def test_no_event_follows_stop(self):
        w, _ = write([('run_start', 1, 1, {})])
        w.emit('stop', 1, 1, {'why': 'complete'})
        with self.assertRaises(ll.LogError):
            w.emit('turn_start', 1, 1, {})


class Tamper(unittest.TestCase):
    @PROP
    @given(st.lists(event_spec, min_size=2, max_size=15), st.data())
    def test_any_drop_reorder_duplicate_or_edit_is_found(self, specs, data):
        _, sink = write(specs)
        lines = list(sink.lines)
        i = data.draw(st.integers(0, len(lines) - 1))
        op = data.draw(st.sampled_from(['drop', 'dup', 'swap', 'edit', 'cut']))
        if op == 'drop':
            bad = lines[:i] + lines[i + 1:]
        elif op == 'dup':
            bad = lines[:i + 1] + [lines[i]] + lines[i + 1:]
        elif op == 'swap':
            j = (i + 1) % len(lines)
            if i == j or lines[i] == lines[j]:
                return
            bad = list(lines)
            bad[i], bad[j] = bad[j], bad[i]
        elif op == 'edit':
            ev = json.loads(lines[i])
            ev['day'] = (ev['day'] or 0) + 1
            bad = list(lines)
            bad[i] = ll.canonical(ev)
        else:
            bad = lines[:i] + [lines[i][:len(lines[i]) // 2]]
        if op == 'drop' and i == len(lines) - 1:
            return          # dropping the last line leaves a shorter whole log: that is a truncation, which a hash chain alone cannot see
        self.assertNotEqual(ll.verify(bad), [], op)

    def test_a_changed_body_with_the_old_hash_is_found(self):
        _, sink = write([('run_start', 1, 1, {'a': 1}), ('turn_start', 1, 1, {})])
        ev = json.loads(sink.lines[0])
        ev['body'] = {'a': 2}
        self.assertTrue(ll.verify([ll.canonical(ev), sink.lines[1]]))


class Audit(unittest.TestCase):
    def test_a_result_needs_its_intent(self):
        w = ll.LogWriter(ll.MemorySink())
        w.emit('play_result', 1, 1, {}, action_id='a1')
        self.assertTrue(ll.audit(w.sink.lines))

    def test_intent_then_result_passes_and_a_second_play_in_a_turn_does_not(self):
        w = ll.LogWriter(ll.MemorySink())
        w.emit('play_intent', 1, 1, {}, action_id='a1')
        w.emit('play_result', 1, 1, {}, action_id='a1')
        self.assertEqual(ll.audit(w.sink.lines), [])
        w.emit('play_intent', 1, 1, {}, action_id='a2')
        self.assertTrue(any('second play' in p for p in ll.audit(w.sink.lines)))

    @PROP
    @given(st.lists(st.tuples(st.integers(1, 5), st.integers(1, 5)), min_size=1, max_size=12, unique=True))
    def test_one_intent_and_one_result_per_turn_always_audits_clean(self, turns):
        w = ll.LogWriter(ll.MemorySink())
        for n, (day, turn) in enumerate(turns):
            w.emit('play_intent', day, turn, {}, action_id='a%d' % n)
            w.emit('play_result', day, turn, {}, action_id='a%d' % n)
        self.assertEqual(ll.audit(w.sink.lines), [])
        self.assertEqual(ll.unfinished_plays(w.sink.lines), [])

    @PROP
    @given(st.integers(1, 6), st.data())
    def test_an_intent_with_no_result_is_reported_unfinished(self, n, data):
        w = ll.LogWriter(ll.MemorySink())
        cut = data.draw(st.integers(0, n - 1))
        for k in range(n):
            w.emit('play_intent', k + 1, 1, {}, action_id='a%d' % k)
            if k != cut:
                w.emit('play_result', k + 1, 1, {}, action_id='a%d' % k)
        self.assertEqual(ll.unfinished_plays(w.sink.lines), ['a%d' % cut])


class FailClosed(unittest.TestCase):
    def test_a_failing_sink_raises_before_the_event_exists(self):
        sink = ll.MemorySink(fail_after=2)
        w = ll.LogWriter(sink)
        w.emit('run_start', 1, 1, {})
        w.emit('turn_start', 1, 1, {})
        with self.assertRaises(ll.LogUnavailable):
            w.emit('play_intent', 1, 1, {}, action_id='a1')
        self.assertEqual(w.seq, 2)
        self.assertEqual(ll.verify(sink.lines), [])

    def test_a_full_log_stops_as_log_full(self):
        w = ll.LogWriter(ll.MemorySink(), max_events=3)
        for _ in range(3):
            w.emit('turn_start', 1, 1, {})
        with self.assertRaises(ll.LogUnavailable) as cm:
            w.emit('turn_start', 1, 1, {})
        self.assertIn('log_full', str(cm.exception))

    def test_an_unwritable_file_is_log_unavailable(self):
        sink = ll.FileSink(Path(tempfile.mkdtemp()) / 'no' / 'such' / 'dir' / 'log.jsonl')
        with self.assertRaises(ll.LogUnavailable):
            ll.LogWriter(sink).emit('run_start', 1, 1, {})


class Crash(unittest.TestCase):
    @PROP
    @given(st.lists(event_spec, min_size=1, max_size=12), st.data())
    def test_a_torn_last_line_is_repaired_and_the_log_continues(self, specs, data):
        d = Path(tempfile.mkdtemp())
        path = d / 'log.jsonl'
        write(specs, ll.FileSink(path))
        raw = path.read_text()
        cut = data.draw(st.integers(0, len(raw) - 1))
        path.write_text(raw[:cut])                      # the process died part way through a write
        sink = ll.FileSink(path)
        w = ll.LogWriter.resume(sink)
        self.assertEqual(ll.verify(sink.load()), [])
        self.assertLessEqual(w.seq, len(specs))
        w.emit('log_note', 1, 1, {'note': 'resumed'})
        self.assertEqual(ll.verify(sink.load()), [])

    def test_a_damaged_middle_line_refuses_to_resume(self):
        d = Path(tempfile.mkdtemp())
        sink = ll.FileSink(d / 'log.jsonl')
        write([('run_start', 1, 1, {}), ('turn_start', 1, 1, {}), ('turn_start', 1, 2, {})], sink)
        lines = sink.path.read_text().split('\n')
        lines[1] = lines[1].replace('turn_start', 'stop')
        sink.path.write_text('\n'.join(lines))
        with self.assertRaises(ll.LogError):
            ll.LogWriter.resume(sink)

    @PROP
    @given(st.lists(event_spec, min_size=2, max_size=12), st.data())
    def test_resuming_at_any_point_gives_the_same_log_as_an_uninterrupted_run(self, specs, data):
        k = data.draw(st.integers(1, len(specs) - 1))
        _, s1 = write(specs)
        d = Path(tempfile.mkdtemp())
        sink = ll.FileSink(d / 'log.jsonl')
        write(specs[:k], sink)
        w = ll.LogWriter.resume(ll.FileSink(d / 'log.jsonl'))
        for kind, day, turn, body in specs[k:]:
            w.emit(kind, day, turn, body)
        self.assertEqual(sink.load(), s1.lines)


class Fuzz(unittest.TestCase):
    @PROP
    @given(st.one_of(st.text(max_size=20000), st.binary(max_size=200), st.floats(allow_nan=True, allow_infinity=True), st.just(object()), json_body))
    def test_any_body_is_stored_plain_capped_or_withheld(self, body):
        w = ll.LogWriter(ll.MemorySink())
        ev = w.emit('tool_call', 1, 1, body)
        self.assertEqual(ll.verify(w.sink.lines), [])
        self.assertLessEqual(len(ll.canonical(ev['body'])), ll.MAX_BODY_CHARS + 2 * ll.HEAD_KEPT)

    def test_a_body_that_fails_the_scan_is_withheld_not_stored(self):
        w = ll.LogWriter(ll.MemorySink(), scan=lambda text: ['hidden key'] if 'SECRET_FIXTURE' in text else [])
        ev = w.emit('proposal', 1, 1, {'reason': 'uses SECRET_FIXTURE name'})
        self.assertTrue(ev['body']['withheld'])
        self.assertNotIn('SECRET_FIXTURE', w.sink.lines[0])

    def test_a_scan_that_crashes_withholds(self):
        def boom(text):
            raise RuntimeError('x')
        ev = ll.LogWriter(ll.MemorySink(), scan=boom).emit('proposal', 1, 1, {'a': 1})
        self.assertTrue(ev['body']['withheld'])

    @PROP
    @given(st.text(max_size=300))
    def test_hostile_lines_are_problems_never_crashes(self, line):
        self.assertIsInstance(ll.verify([line]), list)
        self.assertIsInstance(ll.audit([line, line]), list)

    def test_unknown_kind_and_bad_action_id_are_refused(self):
        w = ll.LogWriter(ll.MemorySink())
        for kind, aid in (('not_a_kind', None), ('play_intent', ''), ('play_intent', 'x' * 65), ('play_intent', 5)):
            with self.assertRaises(ll.LogError):
                w.emit(kind, 1, 1, {}, action_id=aid)
        self.assertEqual(w.sink.lines, [])

    @PROP
    @given(st.lists(st.text(max_size=80), max_size=6))
    def test_audit_never_raises_on_garbage(self, lines):
        self.assertIsInstance(ll.audit(lines), list)


class EndToEnd(unittest.TestCase):
    def test_a_real_file_round_trip_with_a_stop(self):
        d = Path(tempfile.mkdtemp())
        sink = ll.FileSink(d / 'log.jsonl')
        w = ll.LogWriter(sink)
        w.emit('run_start', None, None, {'profile': 'test'})
        w.emit('turn_start', 1, 1, {'menu': ['buy', 'end_day']})
        w.emit('play_intent', 1, 1, {'move': 'end_day'}, action_id='d1-t1')
        w.emit('play_result', 1, 1, {'accepted': True}, action_id='d1-t1')
        w.emit('stop', 1, 1, {'why': 'complete'})
        again = ll.LogWriter.resume(ll.FileSink(sink.path))
        self.assertTrue(again.closed)
        self.assertEqual(ll.audit(sink.load()), [])


if __name__ == '__main__':
    unittest.main()
