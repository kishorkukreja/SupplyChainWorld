"""The manager loop of the next harness version (spec docs/harness-next-version-spec.md, 4.3, 4.4 and 4.9). Plain code, no model call.

One day is a run of turns. A turn is one prompt to the model with a menu of legal move kinds; the model may answer with ONE `propose_move`;
the manager parses it (`harness_moves`), runs the fixed checks (`harness_precheck`), and only then plays it on the world through its own
connection. The model holds no tool that changes the world, so this loop is the only way the world moves.

* A bad proposal is: unparsable, outside the menu, blocked by a check, refused by the world, no proposal, a cut reply, or a request cap hit.
* After `BAD_PER_DAY` bad proposals in one day the manager plays `end_day` with no other move and logs `fallback`. It plays no other default.
* Write-ahead: `play_intent` is logged before the world call and `play_result` after, so a crash leaves the intent that may have happened.
* If a log line cannot be written (`LogUnavailable`) nothing is played: the error goes to the caller, which records a harness loss.
* Every episode ends: a day takes at most `MAX_TURNS_PER_DAY` turns, then the fallback closes it.

The world is reached through a `WorldPort` (`view()` and `play(tool, arguments)`), and the model through a `ModelPort` (`ask(request)`), so the
same loop runs on the host today and inside a sealed container later, and a stand-in model can drive it. Nothing here imports the world, the
simulator or the checker. The decision list is `harness_manager`'s data file and due rules; its tool lists become menus.
All business numbers are PROVISIONAL, needs practitioner value.
"""
import json
from dataclasses import dataclass, field

from . import harness_manager as hmg
from . import harness_moves as mv
from . import harness_precheck as hp

BAD_PER_DAY = 3                 # starting values, PROVISIONAL; reset from the small test before a plan is frozen
REQUESTS_PER_TURN = 8
REQUESTS_PER_DAY = 24
MAX_TURNS_PER_DAY = 12
MAX_BUYS_PER_DECISION = 2
HARNESS_DOMINATED_SHARE = 0.25  # a guess: a run with fallbacks on more than this share of its days is reported apart
MAX_NOTE_CHARS = 200
WORLD_REFUSED = 'world_refused'

TURN_TEMPLATE = ('Day {day} of {horizon}. Decision "{label}".\n{question}\nFacts: {facts}\n{notes}'
                 'You may call propose_move exactly once. Legal moves now: {menu}. One move only; the manager plays it after its checks.')


@dataclass(frozen=True)
class TurnRequest:
    day: int
    turn: int
    decision: str
    menu: frozenset
    prompt: str
    facts: dict = field(default_factory=dict)      # the visible view (for a stand-in model; a real model reads it from the prompt)


@dataclass(frozen=True)
class TurnReply:
    arguments: object           # the raw arguments of propose_move, or None when the model made no proposal
    requests: int = 1           # model requests this turn took
    cut: bool = False           # the reply stopped at the output limit with no complete call


def _clock(view):
    c = view.get('clock') if isinstance(view, dict) else None
    return c if isinstance(c, dict) else {}


def _note(text):
    return ' '.join(str(text).split())[:MAX_NOTE_CHARS]


def turn_prompt(decision, view, menu, notes):
    c = _clock(view)
    sliced = {}
    for path in decision.get('slice') or []:
        node = view
        for part in path.split('.'):
            node = node.get(part) if isinstance(node, dict) else None
        if node is not None:
            sliced[path] = node
    text = ''.join('Note: %s\n' % n for n in notes)
    return TURN_TEMPLATE.format(day=c.get('current_day'), horizon=c.get('horizon_days'), label=decision.get('label', decision['id']),
                                question=decision['question'], facts=hmg.canonical(sliced), notes=text, menu=', '.join(sorted(menu)))


class TurnLoop:
    """Runs one episode. `decisions` is `harness_manager.load_decisions(...)`; `log` is a `harness_livelog.LogWriter`."""

    def __init__(self, model, world, decisions, log, *, bad_per_day=BAD_PER_DAY, skip_info_decisions=True, on_check_fault=None):
        self.model, self.world, self.log = model, world, log
        self.manager = hmg.Manager(decisions)
        self.decisions = {d['id']: d for d in decisions['decisions']}
        self.bad_per_day, self.skip_info = bad_per_day, skip_info_decisions
        self.on_check_fault = on_check_fault
        self.day = None
        self.bad_today = self.requests_today = self.turns_today = 0
        self.stats = {'days': 0, 'turns': 0, 'plays': 0, 'bad': {}, 'fallback_days': [], 'model_requests': 0, 'check_faults': 0, 'blocked': 0}
        self.stop = None

    # ---- bookkeeping
    def _new_day(self, day):
        self.day, self.bad_today, self.requests_today, self.turns_today = day, 0, 0, 0
        self.stats['days'] += 1

    def _bad(self, code, detail, turn):
        self.bad_today += 1
        self.stats['bad'][code] = self.stats['bad'].get(code, 0) + 1
        self.log.emit('bad_proposal', self.day, turn, {'code': code, 'detail': _note(detail), 'bad_today': self.bad_today})
        return _note(detail)

    def _play(self, tool, args, turn):
        """Write-ahead, then the world call, then the result. Returns the world's reply dict."""
        aid = args['action_id']
        self.log.emit('play_intent', self.day, turn, {'tool': tool, 'arguments': {k: v for k, v in args.items() if k != 'action_id'}}, action_id=aid)
        reply = self.world.play(tool, args)
        accepted = isinstance(reply, dict) and reply.get('accepted') is True
        reason = '' if accepted else _note((reply or {}).get('reason', '') if isinstance(reply, dict) else 'no answer')
        self.log.emit('play_result', self.day, turn, {'accepted': accepted, 'reason': reason}, action_id=aid)
        self.stats['plays'] += 1
        return reply

    # ---- one decision
    def _decide(self, d, view):
        """Turns until the decision is finished or the day has no bad proposals left. Returns True when the day was closed in this decision."""
        menu = mv.menu_for_tools(d['allowed_tools'])
        notes, buys = [], 0
        while self.bad_today < self.bad_per_day and self.turns_today < MAX_TURNS_PER_DAY:
            self.turns_today += 1
            turn = self.turns_today
            self.stats['turns'] += 1
            self.log.emit('turn_start', self.day, turn, {'decision': d['id'], 'menu': sorted(menu)})
            request = TurnRequest(self.day, turn, d['id'], menu, turn_prompt(d, view, menu, notes), view)
            reply = self.model.ask(request)
            self.requests_today += reply.requests
            self.stats['model_requests'] += reply.requests
            if reply.requests > REQUESTS_PER_TURN or self.requests_today > REQUESTS_PER_DAY:
                notes = [self._bad(mv.REQUEST_CAP, 'too many requests this turn or day', turn)]
                continue
            if reply.arguments is None:
                code = mv.CUT_REPLY if reply.cut else mv.NO_PROPOSAL
                notes = [self._bad(code, 'call propose_move once with a legal move', turn)]
                continue
            parsed = mv.parse_proposal(reply.arguments)
            if isinstance(parsed, mv.BadProposal):
                notes = [self._bad(parsed.code, parsed.detail, turn)]
                continue
            bad = mv.in_menu(parsed.move, menu)
            self.log.emit('proposal', self.day, turn, {'move': parsed.move.kind, 'arguments': _move_args(parsed.move),
                                                       'reason_model_written': parsed.reason})
            if bad is not None:
                notes = [self._bad(bad.code, bad.detail, turn)]
                continue
            move = parsed.move
            if move.kind == 'pass':
                return False
            tool, args = mv.to_world_call(move, 'v1-d%s-t%d' % (self.day, turn))
            view = self.world.view()
            block = hp.check_action(view, tool, args, self._fault)
            self.log.emit('check_result', self.day, turn, {'passed': block is None})
            if block is not None:
                self.stats['blocked'] += 1
                self.log.emit('block', self.day, turn, {'rule': block.rule, 'reason': _note(block.reason)})
                notes = [self._bad(mv.BLOCKED, '%s: %s' % (block.rule, block.reason), turn)]
                continue
            result = self._play(tool, args, turn)
            if not (isinstance(result, dict) and result.get('accepted') is True):
                notes = [self._bad(WORLD_REFUSED, 'the world refused: %s' % _note((result or {}).get('reason', '') if isinstance(result, dict) else ''), turn)]
                view = self.world.view()
                continue
            view = self.world.view()
            if move.kind == 'end_day':
                return True
            if move.kind == 'buy' and (buys := buys + 1) < MAX_BUYS_PER_DECISION:
                notes = ['that purchase was accepted; you may make one more or pass']
                continue
            return False
        return False

    def _fault(self, name):
        self.stats['check_faults'] += 1
        if self.on_check_fault is not None:
            self.on_check_fault(name)

    def _fallback(self, why):
        """Close the day with end_day and nothing else."""
        self.turns_today += 1
        turn = self.turns_today
        self.stats['turns'] += 1
        self.stats['fallback_days'].append(self.day)
        self.log.emit('fallback', self.day, turn, {'why': why, 'bad_today': self.bad_today})
        tool, args = mv.to_world_call(mv.EndDay(), 'v1-d%s-fb' % self.day)
        self._play(tool, args, turn)

    # ---- the episode
    def run(self):
        self.log.emit('run_start', None, None, {'bad_per_day': self.bad_per_day, 'requests_per_turn': REQUESTS_PER_TURN,
                                                'requests_per_day': REQUESTS_PER_DAY, 'max_turns_per_day': MAX_TURNS_PER_DAY})
        guard = 0
        while True:
            guard += 1
            view = self.world.view()
            if _clock(view).get('phase') != 'action':
                self.stop = 'complete'
                break
            if guard > 100000:
                self.stop = 'loop_guard'
                break
            day = _clock(view).get('current_day')
            if day != self.day:
                self._new_day(day)
            closed = False
            while not closed and self.bad_today < self.bad_per_day and self.turns_today < MAX_TURNS_PER_DAY:
                try:
                    d = self.manager.next(view)
                except hmg.ManagerError:
                    break
                if d is None:
                    break
                menu = mv.menu_for_tools(d['allowed_tools'])
                if self.skip_info and menu == frozenset({'pass'}):
                    self.manager.note_decision_done(d, view)
                    continue
                closed = self._decide(d, view)
                view = self.world.view()
                self.manager.note_decision_done(d, view)
                if _clock(view).get('phase') != 'action':
                    closed = True
            if not closed and _clock(view).get('phase') == 'action' and _clock(view).get('current_day') == self.day:
                self._fallback('bad proposals' if self.bad_today >= self.bad_per_day else 'no legal move closed the day')
            self.log.emit('day_end', self.day, self.turns_today, {'bad_today': self.bad_today, 'requests_today': self.requests_today})
        self.log.emit('stop', self.day, self.turns_today, {'why': self.stop})
        return self.summary()

    def summary(self):
        days = max(self.stats['days'], 1)
        fb = len(self.stats['fallback_days'])
        return dict(self.stats, stop=self.stop, fallback_share=round(fb / days, 4), harness_dominated=fb / days > HARNESS_DOMINATED_SHARE)


def _move_args(move):
    return {k: getattr(move, k) for k in ('choice', 'quantity') if hasattr(move, k)}


class SessionPort:
    """A WorldPort over an in-process `world_mcp_v9.WorldSessionV9` (or any object with `.call(tool, arguments) -> JSON text`): the
    manager's own connection. Tests and host runs use it; a sealed container uses a relay that offers the same two methods."""

    def __init__(self, session):
        self.session = session

    def _call(self, tool, arguments):
        raw = self.session.call(tool, arguments)
        return json.loads(raw) if isinstance(raw, str) else raw

    def view(self):
        r = self._call('read_state', {})
        return r['data'] if isinstance(r, dict) and isinstance(r.get('data'), dict) else {'clock': {'phase': 'complete'}}

    def play(self, tool, arguments):
        return self._call(tool, arguments)
