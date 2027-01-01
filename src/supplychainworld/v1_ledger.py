"""The run ledger (spec docs/harness-next-version-spec.md, 4.13): the record later parts (compaction, memory) will read.

The manager writes it in code, beside the live log. The model never writes it and cannot edit it. It holds the goal as the model was told it, the
visible state on day 1, and one `transition` for every manager turn: the parsed move, the visible state before and after (a hash, and what changed), the
result, any block or fallback, and the plan version in force. The only free text that came from the model sits in `model_written` fields, capped.

Lines are hash-chained like the live log (`harness_livelog`), so a missing or edited line shows. Only agent-visible views go in: no fixture name,
no hidden parameter. If a line cannot be written the manager does not play (`LedgerUnavailable`, the same rule as the live log).
All numbers here are whatever the world showed; nothing in this file is a practitioner-confirmed value.
"""
import json

from . import v1_livelog as ll

SCHEMA = 'harness-ledger-1'
TYPES = ('goal', 'start_state', 'transition', 'end')
OUTCOMES = ('played', 'refused', 'blocked', 'bad_proposal', 'pass', 'fallback', 'planned', 'preview')
MAX_TEXT = 200
MAX_CHANGES = 40
MAX_LINES = 20000


class LedgerError(ValueError):
    pass


class LedgerUnavailable(RuntimeError):
    pass


def core(view):
    """The view without `last_outcome`. That field counts every call the world answered, the manager's own reads included, so it depends on how many
    reads were made and not on the plant's state. What each move did is recorded in the transition (outcome, world reason)."""
    return {k: v for k, v in view.items() if k != 'last_outcome'} if isinstance(view, dict) else view


def view_hash(view):
    return ll.sha256_text(ll.canonical(core(view)))


def _flat(value, path=''):
    if isinstance(value, dict):
        out = {}
        for k in sorted(value, key=str):
            out.update(_flat(value[k], '%s/%s' % (path, k)))
        return out
    if isinstance(value, list):
        out = {}
        for i, v in enumerate(value):
            out.update(_flat(v, '%s[%d]' % (path, i)))
        if not value:
            out[path] = []
        return out
    return {path: value}


def view_diff(before, after):
    """What changed between two visible views: {path: [old, new]}, capped, paths sorted. A missing side is None."""
    a, b = _flat(core(before)), _flat(core(after))
    changed = {p: [a.get(p), b.get(p)] for p in sorted(set(a) | set(b)) if a.get(p) != b.get(p)}
    if len(changed) > MAX_CHANGES:
        keep = dict(list(changed.items())[:MAX_CHANGES])
        keep['...'] = ['%d more changes' % (len(changed) - MAX_CHANGES), None]
        return keep
    return changed


def _text(value):
    return ' '.join(str(value).split())[:MAX_TEXT]


def _line(seq, prev, typ, body):
    line = {'schema': SCHEMA, 'seq': seq, 'prev': prev, 'type': typ, 'body': body}
    line['hash'] = ll.sha256_text(ll.canonical({k: v for k, v in line.items() if k != 'hash'}))
    return line


class LedgerWriter:
    def __init__(self, sink, *, max_lines=MAX_LINES):
        self.sink, self.max_lines = sink, max_lines
        self.seq, self.prev = 0, ll.GENESIS
        self._last_view = None
        self._started = False

    def _emit(self, typ, body):
        if typ not in TYPES:
            raise LedgerError('unknown ledger type %r' % (typ,))
        if self.seq >= self.max_lines:
            raise LedgerUnavailable('ledger_full')
        line = _line(self.seq + 1, self.prev, typ, body)
        try:
            self.sink.append(json.dumps(line, sort_keys=True, ensure_ascii=True))
        except LedgerUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - any write failure stops play
            raise LedgerUnavailable('ledger write failed: %s' % type(exc).__name__) from exc
        self.seq, self.prev = line['seq'], line['hash']
        return line

    def goal(self, goal_view, first_prompt):
        """`goal_view` is the order list, due days, tiers, budget and horizon exactly as the model can see them."""
        return self._emit('goal', {'goal': goal_view, 'first_prompt_sha256': ll.sha256_text(first_prompt)})

    def start(self, view):
        self._last_view, self._started = view, True
        return self._emit('start_state', {'view': view, 'view_sha256': view_hash(view)})

    def end(self, why):
        """The closing line. A finished ledger ends with it, so a line cut off the tail shows (`verify(lines, complete=True)`)."""
        if self.seq == 0:
            return None
        return self._emit('end', {'why': _text(why), 'lines_before': self.seq})

    def transition(self, *, day, turn, move, before, after, outcome, move_args=None, world_reason='', block=None, fallback=None, plan_version=1, model_reason=''):
        if not self._started:
            raise LedgerError('transition before start_state')
        if outcome not in OUTCOMES:
            raise LedgerError('unknown outcome %r' % (outcome,))
        body = {'day': day, 'turn': turn, 'move': move if move is not None else 'none', 'move_args': move_args or {}, 'outcome': outcome,
                'world_reason': _text(world_reason), 'block': block, 'fallback': fallback, 'plan_version': plan_version,
                'state_before_sha256': view_hash(before), 'state_after_sha256': view_hash(after),
                'changes': view_diff(self._last_view, after), 'model_written': {'reason': _text(model_reason)}}
        self._last_view = after
        return self._emit('transition', body)


class FileSink(ll.FileSink):
    """The ledger file sink is the live log's (fsynced append, a torn last line repaired on load)."""


def parse(lines):
    events, problems = [], []
    for n, raw in enumerate(lines, 1):
        try:
            rec = json.loads(raw)
        except (ValueError, RecursionError):
            problems.append('line %d is not JSON' % n)
            continue
        if not isinstance(rec, dict) or rec.get('schema') != SCHEMA or rec.get('type') not in TYPES or not isinstance(rec.get('body'), dict):
            problems.append('line %d is not a ledger line' % n)
            continue
        events.append(rec)
    return events, problems


def verify(lines, complete=True):
    """Problems with the chain: empty when whole (schema, seq rising by one from 1, each prev, each hash, the first line a goal)."""
    events, problems = parse(lines)
    prev, seq = ll.GENESIS, 0
    for rec in events:
        seq += 1
        if rec.get('seq') != seq:
            problems.append('seq %r where %d was expected' % (rec.get('seq'), seq))
        if rec.get('prev') != prev:
            problems.append('seq %d: prev does not match the line before' % seq)
        want = ll.sha256_text(ll.canonical({k: v for k, v in rec.items() if k != 'hash'}))
        if rec.get('hash') != want:
            problems.append('seq %d: hash does not match the line' % seq)
        prev = rec.get('hash', '')
    if events and events[0]['type'] != 'goal':
        problems.append('the first line is not the goal')
    if complete and events and events[-1]['type'] != 'end':
        problems.append('the ledger has no end line (a tail was cut, or the run is still open)')
    if complete and not events:
        problems.append('the ledger is empty')
    return problems


def rebuild_from_livelog(log_lines):
    """The moves and outcomes the live log recorded, per turn: [(day, turn, move_kind, outcome)]. The ledger's transitions must equal this list,
    which is how the two records are tied together without trusting either alone."""
    events, _ = ll.parse(log_lines)
    turns, order = {}, []
    for e in events:
        key = (e['day'], e['turn'])
        if e['kind'] == 'turn_start' or e['kind'] == 'fallback':
            if key not in turns:
                turns[key] = {'move': 'none', 'outcome': 'bad_proposal'}
                order.append(key)
            if e['kind'] == 'fallback':
                turns[key] = {'move': 'end_day', 'outcome': 'fallback'}
        elif key in turns:
            t = turns[key]
            if e['kind'] == 'proposal':
                t['move'] = e['body'].get('move', 'none')
                t['outcome'] = 'pass' if t['move'] == 'pass' else 'bad_proposal'
            elif e['kind'] == 'block':
                t['outcome'] = 'blocked'
            elif e['kind'] == 'plan':
                t['outcome'] = 'planned'
            elif e['kind'] == 'preview':
                t['outcome'] = 'preview' if 'projections' in e['body'] else t['outcome']
            elif e['kind'] == 'bad_proposal':
                code = e['body'].get('code')
                t['outcome'] = 'blocked' if code == 'blocked' else 'refused' if code == 'world_refused' else 'bad_proposal'
            elif e['kind'] == 'play_result' and t['outcome'] != 'fallback':
                t['outcome'] = 'played' if e['body'].get('accepted') else 'refused'
    return [(d, t, turns[(d, t)]['move'], turns[(d, t)]['outcome']) for (d, t) in order]
