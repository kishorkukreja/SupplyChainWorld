"""The live log of the next harness version (spec: docs/harness-next-version-spec.md, section 4.1).

Every event of a run is written, one line at a time, to an append-only file (or to any sink that takes a line), as it happens and not at the
end. Each line carries a sequence number and the hash of the line before it, so a dropped, changed, reordered or truncated line is found by
`verify`. The write-ahead rule: the manager logs `play_intent` before it calls the world and `play_result` after, so after a crash the
last intent with no result says which play may have happened (the world's `action_id` makes repeating it safe).

Fail closed: when a line cannot be written the writer raises `LogUnavailable` and the caller must not play. A crash that tears the last line
of a file is repaired on resume (the torn line is dropped); a damaged line anywhere else is an error, never silently skipped.

Pure: no model, no network, no clock, no world import. The host-side transport (an append endpoint on the shim's loopback) is a sink that
the Harbor stage supplies; this module only needs `sink.append(line) -> None` and can raise on failure. Bodies hold what the model was shown
or said, never hidden scenario data: the caller's leak scan runs through the optional `scan` callback, and a body that fails it is withheld.
All business numbers are PROVISIONAL, needs practitioner value.
"""
import hashlib
import json
import os
from pathlib import Path

SCHEMA = 'harness-livelog-1'
GENESIS = '0' * 64
KINDS = ('run_start', 'turn_start', 'model_request', 'tool_call', 'proposal', 'bad_proposal', 'check_result', 'preview', 'play_intent',
         'play_result', 'block', 'fallback', 'plan', 'replan', 'advisor', 'day_end', 'log_note', 'stop')
MAX_BODY_CHARS = 4000
MAX_EVENTS = 50000
MAX_TEXT = 200
HEAD_KEPT = 1000


class LogError(ValueError):
    """The log is damaged or an event is malformed."""


class LogUnavailable(RuntimeError):
    """A line could not be written. The caller must not play any move."""


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)


def sha256_text(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()


def _event_hash(event):
    return sha256_text(canonical({k: v for k, v in event.items() if k != 'hash'}))


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def fit_body(body, scan=None):
    """The body as it is stored: a plain JSON value under the size cap. Too large: a head and the hash of the whole. Fails the scan, or is
    not plain JSON: withheld (only the count of problems is kept). Never raises."""
    try:
        text = canonical(body)
    except (TypeError, ValueError, RecursionError):
        return {'withheld': True, 'why': 'not plain JSON'}
    if scan is not None:
        try:
            problems = list(scan(text))
        except Exception:      # noqa: BLE001 - a broken scan withholds, it never lets text through
            problems = ['scan failed']
        if problems:
            return {'withheld': True, 'why': 'leak scan', 'problems': len(problems)}
    if len(text) <= MAX_BODY_CHARS:
        return json.loads(text)
    return {'truncated': True, 'chars': len(text), 'sha256': sha256_text(text), 'head': text[:HEAD_KEPT]}


def make_event(seq, prev_hash, kind, day, turn, body, *, action_id=None, scan=None):
    if kind not in KINDS:
        raise LogError('unknown event kind %r' % (str(kind)[:MAX_TEXT],))
    if not _whole(seq) or seq < 1:
        raise LogError('seq must be a whole number from 1')
    if action_id is not None and (not isinstance(action_id, str) or not 0 < len(action_id) <= 64):
        raise LogError('action_id is text of 1 to 64 characters')
    event = {'schema': SCHEMA, 'seq': seq, 'prev': prev_hash, 'kind': kind, 'day': day if _whole(day) else None,
             'turn': turn if _whole(turn) else None, 'action_id': action_id, 'body': fit_body(body, scan)}
    event['hash'] = _event_hash(event)
    return event


# ---- sinks
class FileSink:
    """One append-only file, one fsynced line per event."""

    def __init__(self, path):
        self.path = Path(path)

    def append(self, line):
        try:
            with open(self.path, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
                f.flush()
                os.fsync(f.fileno())
        except OSError as exc:
            raise LogUnavailable('log line not written: %s' % type(exc).__name__) from None

    def load(self):
        """The complete lines on disk. A last line with no newline is a torn write: dropped from the file and from the result."""
        if not self.path.exists():
            return []
        raw = self.path.read_bytes().decode('utf-8', 'replace')
        if raw and not raw.endswith('\n'):
            keep = raw[:raw.rfind('\n') + 1]
            self.path.write_text(keep, encoding='utf-8')
            raw = keep
        return [ln for ln in raw.split('\n') if ln != '']


class MemorySink:
    """For tests and for a stand-in host: lines in a list. `fail_after` raises LogUnavailable once that many lines are held."""

    def __init__(self, fail_after=None):
        self.lines, self.fail_after = [], fail_after

    def append(self, line):
        if self.fail_after is not None and len(self.lines) >= self.fail_after:
            raise LogUnavailable('log line not written: sink refused')
        self.lines.append(line)

    def load(self):
        return list(self.lines)


# ---- verification
def parse(lines):
    """(events, problems). A line that is not a JSON object with the fields of an event is a problem and is not returned."""
    events, problems = [], []
    for n, line in enumerate(lines, 1):
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            problems.append('line %d is not JSON' % n)
            continue
        if not isinstance(ev, dict) or set(ev) != {'schema', 'seq', 'prev', 'kind', 'day', 'turn', 'action_id', 'body', 'hash'}:
            problems.append('line %d is not an event' % n)
            continue
        events.append(ev)
    return events, problems


def verify(lines):
    """The problems with a log: empty when the chain is whole. Checks the schema, the kind, a seq that rises by one from 1, each `prev`,
    and each hash recomputed from the line. The first break is reported with its line; later lines are still checked from that line's own hash."""
    events, problems = parse(lines)
    if problems:
        return problems
    if len(events) > MAX_EVENTS:
        problems.append('more than %d events' % MAX_EVENTS)
    prev = GENESIS
    for n, ev in enumerate(events, 1):
        if ev['schema'] != SCHEMA:
            problems.append('line %d has the wrong schema' % n)
        if ev['kind'] not in KINDS:
            problems.append('line %d has an unknown kind' % n)
        if ev['seq'] != n or not _whole(ev['seq']):
            problems.append('line %d has seq %r, expected %d' % (n, ev['seq'], n))
        if ev['prev'] != prev:
            problems.append('line %d does not follow line %d' % (n, n - 1))
        try:
            ok = ev['hash'] == _event_hash(ev)
        except (TypeError, ValueError, RecursionError):
            ok = False
        if not ok:
            problems.append('line %d has a wrong hash' % n)
        prev = ev['hash'] if isinstance(ev['hash'], str) else prev
    return problems


def audit(lines):
    """Rules every log must keep whatever the manager did (an independent reading of the log: it imports nothing from the manager).
    * each `play_result` follows a `play_intent` with the same action id, on the same day and turn, and each intent has at most one result;
    * at most one `play_intent` in a turn (one world change a turn);
    * no event follows `stop`.
    Returns problems (empty when the log keeps them). A log that fails `verify` is reported as such first."""
    problems = verify(lines)
    if problems:
        return problems
    events, _ = parse(lines)
    open_intent, per_turn, stopped = {}, {}, False
    for n, ev in enumerate(events, 1):
        if stopped:
            problems.append('line %d follows stop' % n)
        kind, key = ev['kind'], (ev['day'], ev['turn'])
        if kind == 'stop':
            stopped = True
        elif kind == 'play_intent':
            per_turn[key] = per_turn.get(key, 0) + 1
            if per_turn[key] > 1:
                problems.append('line %d is a second play in day %r turn %r' % (n, ev['day'], ev['turn']))
            if ev['action_id'] is None:
                problems.append('line %d is a play with no action id' % n)
            elif ev['action_id'] in open_intent:
                problems.append('line %d repeats the intent %s' % (n, ev['action_id']))
            else:
                open_intent[ev['action_id']] = key
        elif kind == 'play_result':
            want = open_intent.pop(ev['action_id'], None) if ev['action_id'] is not None else None
            if want is None:
                problems.append('line %d is a result with no intent' % n)
            elif want != key:
                problems.append('line %d is a result in another day or turn than its intent' % n)
    return problems


def unfinished_plays(lines):
    """The action ids with an intent and no result: what may or may not have reached the world when the run stopped."""
    events, _ = parse(lines)
    open_intent = {}
    for ev in events:
        if ev['kind'] == 'play_intent' and ev['action_id'] is not None:
            open_intent[ev['action_id']] = ev
        elif ev['kind'] == 'play_result':
            open_intent.pop(ev['action_id'], None)
    return list(open_intent)


# ---- the writer
class LogWriter:
    """Appends events to a sink and keeps the chain. `resume` continues a log that is already in the sink (after verifying it)."""

    def __init__(self, sink, *, scan=None, max_events=MAX_EVENTS):
        self.sink, self.scan, self.max_events = sink, scan, max_events
        self.seq, self.prev, self.closed = 0, GENESIS, False

    @classmethod
    def resume(cls, sink, **kw):
        w = cls(sink, **kw)
        lines = sink.load()
        problems = verify(lines)
        if problems:
            raise LogError('the log cannot be resumed: %s' % problems[0])
        if lines:
            last = json.loads(lines[-1])
            w.seq, w.prev, w.closed = last['seq'], last['hash'], last['kind'] == 'stop'
        return w

    def emit(self, kind, day=None, turn=None, body=None, *, action_id=None):
        """Write one event and return it. Raises LogUnavailable when it cannot be written (do not play) and LogError when the event is malformed
        or the log is full or closed."""
        if self.closed:
            raise LogError('the log is closed: no event follows stop')
        if self.seq >= self.max_events:
            raise LogUnavailable('log_full')
        event = make_event(self.seq + 1, self.prev, kind, day, turn, {} if body is None else body, action_id=action_id, scan=self.scan)
        self.sink.append(canonical(event))
        self.seq, self.prev = event['seq'], event['hash']
        self.closed = kind == 'stop'
        return event
