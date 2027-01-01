"""The manager loop of the next harness version (spec docs/harness-next-version-spec.md, 4.3, 4.4 and 4.9). Plain code, no model call.

One day is a run of turns. A turn is one prompt to the model with a menu of legal move kinds; the model may answer with ONE `propose_move`;
the manager parses it (`v1_moves`), runs the fixed checks (`harness_precheck`), and only then plays it on the world through its own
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
from . import v1_moves as mv
from . import harness_precheck as hp
from . import harness_whatif as hw
from . import harness_domain as hd

BAD_PER_DAY = 3                 # starting values, PROVISIONAL; reset from the small test before a plan is frozen
REQUESTS_PER_TURN = 8
REQUESTS_PER_DAY = 24
MAX_TURNS_PER_DAY = 12
MAX_BUYS_PER_DECISION = 2
HARNESS_DOMINATED_SHARE = 0.25  # a guess: a run with fallbacks on more than this share of its days is reported apart
MAX_NOTE_CHARS = 200
WORLD_REFUSED = 'world_refused'
MAX_REPLANS = 3
ADVICE_NOTE_CHARS = 600         # the advice shown to the model is capped so a decision message stays small
BAD_RUN_TO_ASK = 2              # bad proposals in a row that make the manager ask the adviser (spec 4.7)
MAX_PLAN_CHARS = 1200
SUMS_DECISIONS = ('check_delay', 'recovery_purchase', 'production_release')
PREVIEW_MENU = frozenset({'confirm', 'buy', 'pass'})    # the turn after a preview: play it, send one revised buy, or drop it
PLAN_TEMPLATE = ('Day {day} of {horizon}. {why}\nWrite a short plan (at most 120 words): what you expect, what you will watch and what you will do first.\n'
                 'Call propose_move with move "plan" and text. Legal moves now: plan. No other move is legal until a plan is kept.\nFacts: {facts}\n{notes}')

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


def plan_signature(view):
    """The few visible facts whose change makes the manager ask for a new plan (spec 4.6). Read off the view by code; the model is not asked."""
    st = view.get('state') if isinstance(view.get('state'), dict) else {}
    offers = ((view.get('rules') or {}).get('recovery_offers') or {}) if isinstance(view.get('rules'), dict) else {}
    return {'notices': len(st.get('notices') or []), 'signals': len(st.get('signals') or []),
            'cancelled': sorted(str(o.get('order_id')) for o in (st.get('orders') or []) if isinstance(o, dict) and o.get('cancelled_by')),
            'arrivals': {str(x.get('lot_id')): x.get('arrival_day') for x in (st.get('lots') or []) if isinstance(x, dict) and not x.get('received')},
            'budget_zero': offers.get('budget_remaining') == 0}


def replan_reason(old, new):
    """Why the plan must be rewritten, or None. Exactly four causes: a new signal or notice, an order cancelled, the arrival day of a lot already
    in the last signature changed, the recovery budget newly at zero."""
    if new['notices'] > old['notices'] or new['signals'] > old['signals']:
        return 'a new signal or notice appeared'
    if set(new['cancelled']) - set(old['cancelled']):
        return 'an order was cancelled'
    if any(old['arrivals'][k] != new['arrivals'][k] for k in old['arrivals'] if k in new['arrivals']):
        return 'the arrival day of a lot changed'
    if new['budget_zero'] and not old['budget_zero']:
        return 'the recovery budget is used up'
    return None


class TurnLoop:
    """Runs one episode. `decisions` is `harness_manager.load_decisions(...)`; `log` is a `v1_livelog.LogWriter`."""

    def __init__(self, model, world, decisions, log, *, bad_per_day=BAD_PER_DAY, skip_info_decisions=True, on_check_fault=None, ledger=None, plan_gate=False, advisor=None, preview=False, skills=None, calculators=False, max_requests=None):
        self.model, self.world, self.log, self.ledger = model, world, log, ledger
        self.plan_gate, self.plan_text, self.plan_version, self.replans, self._sig = plan_gate, '', 0, 0, None
        self.advisor, self._attempts, self._advice, self.bad_run = advisor, [], None, 0
        self.preview, self.skills, self.calculators = preview, skills, calculators
        self.max_requests = max_requests      # one cap per episode, the same for every arm of a comparison (the shim refuses the basic arm at the same number)
        self._turn_before, self._turn_move, self._turn_args, self._turn_reason = None, None, {}, ''
        self._cached, self._dirty = None, True
        self.manager = hmg.Manager(decisions)
        self.decisions = {d['id']: d for d in decisions['decisions']}
        self.bad_per_day, self.skip_info = bad_per_day, skip_info_decisions
        self.on_check_fault = on_check_fault
        self.day = None
        self.bad_today = self.requests_today = self.turns_today = 0
        self.stats = {'days': 0, 'turns': 0, 'plays': 0, 'bad': {}, 'fallback_days': [], 'model_requests': 0, 'check_faults': 0, 'blocked': 0, 'world_reads': 0, 'advisor_calls': 0, 'prompt_chars': 0, 'max_prompt_chars': 0, 'previews': 0, 'skill_blocks': 0, 'sums_blocks': 0}
        self.stop = None

    # ---- bookkeeping
    def _new_day(self, day):
        self.day, self.bad_today, self.requests_today, self.turns_today = day, 0, 0, 0
        self.stats['days'] += 1

    # ---- reading the world. The world accepts 12 calls a day other than advance_day, reads included (`attempt_limit`), so every manager read
    # takes a call from the moves the model may make. The manager therefore reads once at the start and once after each accepted play, and the
    # model's own reads are served from this copy (`read`), never from the world.
    def _view(self):
        if self._dirty or self._cached is None:
            self._cached, self._dirty = self.world.view(), False
            self.stats['world_reads'] += 1
        return self._cached

    def read(self, tool, arguments=None):
        """What the model's read tools answer: the manager's copy of what the world shows, in the world's reply shape."""
        view = self._view()
        if tool == 'read_state':
            return {'accepted': True, 'data': view}
        if tool == 'read_recovery_offers':
            return {'accepted': True, 'data': (view.get('rules') or {}).get('recovery_offers')}
        if tool == 'read_scorecard':
            return self.world.play('read_scorecard', {}) if _clock(view).get('phase') != 'action' else {'accepted': False, 'reason': 'the scorecard is available when the episode is complete'}
        return {'accepted': False, 'reason': 'not a read tool'}

    # ---- the run ledger (spec 4.13): written by this code from visible views only
    def _ledger_start(self, view, prompt):
        if self.ledger is not None and self.ledger.seq == 0:
            goal = {'horizon_days': _clock(view).get('horizon_days'), 'rules': view.get('rules'), 'lateness_cost': view.get('lateness_cost')}
            self.ledger.goal(goal, prompt)
            self.ledger.start(view)

    def _ledger_turn(self, turn, outcome, reason='', block=None, fallback=None):
        if self.ledger is not None and self._turn_before is not None:
            self.ledger.transition(day=self.day, turn=turn, move=self._turn_move, before=self._turn_before, after=self._view(), outcome=outcome, move_args=self._turn_args, plan_version=self.plan_version,
                                   world_reason=reason, block=block, fallback=fallback, model_reason=self._turn_reason)

    def _bad(self, code, detail, turn):
        outcome = {mv.BLOCKED: 'blocked', WORLD_REFUSED: 'refused'}.get(code, 'bad_proposal')
        self._ledger_turn(turn, outcome, detail, block={'rule': code, 'reason': _note(detail)} if outcome == 'blocked' else None)
        self.bad_today += 1
        self.bad_run += 1
        if outcome in ('blocked', 'refused'):
            self._attempts.append({'day': self.day, 'tool': 'commit_recovery' if self._turn_move == 'buy' else 'release_production', 'accepted': False, 'reason': _note(detail)})
        self.stats['bad'][code] = self.stats['bad'].get(code, 0) + 1
        self.log.emit('bad_proposal', self.day, turn, {'code': code, 'detail': _note(detail), 'bad_today': self.bad_today})
        return _note(detail)

    def _play(self, tool, args, turn):
        """Write-ahead, then the world call, then the result. Returns the world's reply dict."""
        aid = args['action_id']
        self.log.emit('play_intent', self.day, turn, {'tool': tool, 'arguments': {k: v for k, v in args.items() if k != 'action_id'}}, action_id=aid)
        reply = self.world.play(tool, args)
        if isinstance(reply, dict) and reply.get('accepted') is True:
            self._dirty = True          # the state changed: the next read refreshes the copy
        accepted = isinstance(reply, dict) and reply.get('accepted') is True
        reason = '' if accepted else _note((reply or {}).get('reason', '') if isinstance(reply, dict) else 'no answer')
        self.log.emit('play_result', self.day, turn, {'accepted': accepted, 'reason': reason}, action_id=aid)
        self.stats['plays'] += 1
        return reply

    # ---- one decision
    def _decide(self, d, view):
        """Turns until the decision is finished or the day has no bad proposals left. Returns True when the day was closed in this decision."""
        base_menu = mv.menu_for_tools(d['allowed_tools'])
        notes, buys, pending, previewed, seen_first = [], 0, None, False, False
        while self.bad_today < self.bad_per_day and self.turns_today < MAX_TURNS_PER_DAY and not self._capped():
            self.turns_today += 1
            turn = self.turns_today
            self.stats['turns'] += 1
            menu = PREVIEW_MENU if pending is not None else base_menu
            self.log.emit('turn_start', self.day, turn, {'decision': d['id'], 'menu': sorted(menu)})
            self._maybe_ask_after_bad_run(view)
            first_turn = not seen_first
            seen_first = True
            shown = (['Your plan (version %d): %s' % (self.plan_version, self.plan_text)] if self.plan_text else []) + self._take_advice() + (self._method_notes(d, view) if first_turn else []) + notes
            request = TurnRequest(self.day, turn, d['id'], menu, turn_prompt(d, view, menu, shown), view)
            self._ledger_start(view, request.prompt)
            self._turn_before, self._turn_move, self._turn_args, self._turn_reason = view, None, {}, ''
            self._count_prompt(request.prompt)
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
            self._turn_move, self._turn_args, self._turn_reason = parsed.move.kind, _move_args(parsed.move), parsed.reason
            bad = mv.in_menu(parsed.move, menu)
            self.log.emit('proposal', self.day, turn, {'move': parsed.move.kind, 'arguments': _move_args(parsed.move),
                                                       'reason_model_written': parsed.reason})
            if bad is not None:
                notes = [self._bad(bad.code, bad.detail, turn)]
                continue
            move, confirmed = parsed.move, False
            if move.kind == 'confirm':
                move, confirmed, pending = pending, True, None
                self._turn_args = _move_args(move)
            elif pending is not None:
                pending, previewed = None, True          # a revised buy or a pass answers the preview; a revised buy is not previewed again
            if move.kind == 'pass':
                self.bad_run = 0
                self._ledger_turn(turn, 'pass')
                return False
            tool, args = mv.to_world_call(move, 'v1-d%s-t%d' % (self.day, turn))
            view = self._view()
            block = hp.check_action(view, tool, args, self._fault)
            self.log.emit('check_result', self.day, turn, {'passed': block is None})
            if block is not None:
                self.stats['blocked'] += 1
                self.log.emit('block', self.day, turn, {'rule': block.rule, 'reason': _note(block.reason)})
                notes = [self._bad(mv.BLOCKED, '%s: %s' % (block.rule, block.reason), turn)]
                continue
            if self.preview and move.kind == 'buy' and not confirmed and not previewed:
                shown_preview = self._preview(view, move, turn)
                if shown_preview is not None:
                    notes, pending, previewed = [shown_preview], move, True
                    self._ledger_turn(turn, 'preview')
                    continue
            result = self._play(tool, args, turn)
            if not (isinstance(result, dict) and result.get('accepted') is True):
                notes = [self._bad(WORLD_REFUSED, 'the world refused: %s' % _note((result or {}).get('reason', '') if isinstance(result, dict) else ''), turn)]
                view = self._view()
                continue
            view = self._view()
            self.bad_run = 0
            self._ledger_turn(turn, 'played')
            if move.kind == 'end_day':
                return True
            if move.kind == 'buy' and (buys := buys + 1) < MAX_BUYS_PER_DECISION:
                previewed = False
                notes = ['that purchase was accepted; you may make one more or pass']
                continue
            return False
        return False

    # ---- skills and sums (spec 4.10 and 4.8). Both are shown once, on the first turn of a decision. Skills are method text chosen by the decision list; sums are
    # arithmetic on visible contract terms and offers. Neither says what to do.
    def _method_notes(self, d, view):
        out = []
        names = [n for n in d.get('skills') or [] if self.skills and n in self.skills]
        if names:
            self.stats['skill_blocks'] += 1
            out.append(hmg.TEMPLATES['skill_block'].format(text='\n\n'.join(self.skills[n]['body'] for n in names)).strip())
        if self.calculators and d['id'] in SUMS_DECISIONS:
            text = self._sums(view)
            if text:
                self.stats['sums_blocks'] += 1
                out.append(text)
        return out

    def _sums(self, view):
        try:
            ds = hd.domain_state(view)
            parts = []
            for o in ds['orders']:
                undelivered = o['quantity'] - o['delivered'] - o['cancelled']
                if o['status'] == 'open' and undelivered > 0:
                    one, three = hd.lateness_cost(ds, o['order_id'], 1), hd.lateness_cost(ds, o['order_id'], 3)
                    parts.append('order %s: %d undelivered, due day %d, penalty if it stays undelivered: next close $%d, next 3 closes $%d'
                                 % (o['order_id'], undelivered, o['due_day'], one['penalty_usd'], three['penalty_usd']))
            for choice in ('expedite', 'alternate'):
                offer = ds['offers'][choice]
                if offer is not None:
                    parts.append('%s offer today: $%d a unit, arrives day %d, up to %d units; recovery budget left $%d'
                                 % (choice, offer['unit_cost'], offer['arrival_day'], offer['max_units'], ds['budget']['remaining']))
            return ('Sums from the visible terms (arithmetic only, not advice): ' + '; '.join(parts) + '.') if parts else ''
        except (hd.DomainError, KeyError, TypeError, ValueError):
            return ''

    # ---- the what-if preview (spec 4.8). For a buy and nothing else. Two projections, production at the maximum and none, so neither nudges. The manager
    # shows the totals and judges nothing. A preview that cannot be computed is logged and the buy goes on to the checks and the world (the world is the authority).
    def _preview(self, view, move, turn):
        buy = [{'choice': move.choice, 'quantity': move.quantity}]
        out = {}
        try:
            for rule in ('max', 'none'):
                r = hw.whatif(view, buys=buy, production_rule=rule)
                tot = r['totals']
                out[rule] = {'penalties_usd': tot['penalties_total_usd'], 'recovery_spend_usd': tot['recovery_spend_total_usd'], 'net_cost_usd': tot.get('net_cost_usd'),
                             'orders_not_fully_delivered': sorted(o['order_id'] for o in r['orders'] if o['undelivered'] or o['cancelled'])}
        except (hw.hd.DomainError, KeyError, TypeError, ValueError):
            self.log.emit('preview', self.day, turn, {'buy': buy[0], 'error': 'the projection could not be computed'})
            return None
        self.stats['previews'] += 1
        self.log.emit('preview', self.day, turn, {'buy': buy[0], 'projections': out})
        if any(p['orders_not_fully_delivered'] and p['penalties_usd'] for p in out.values()):
            self._ask_advisor('late_order_preview', view)
        return ('Preview of your buy, projected from the facts you can see (it is not a judgement; you decide). With production at the maximum: %s. '
                'With no production released: %s. Answer confirm to play it, send one revised buy, or pass.' % (hmg.canonical(out['max']), hmg.canonical(out['none'])))

    # ---- the adviser (spec 4.7). The manager decides when to ask; the model cannot. The request is built from the visible view and the
    # world's own refusal lines only; nothing the model wrote goes to the adviser. The advice is a text note in the next prompt; it cannot change a move.
    def _ask_advisor(self, trigger, view):
        if self.advisor is None:
            return
        reply = json.loads(self.advisor.call({}, view, self._attempts))
        ok = bool(reply.get('accepted'))
        advice = str((reply.get('data') or {}).get('advice', ''))[:ADVICE_NOTE_CHARS] if ok else ''
        self.log.emit('advisor', self.day, self.turns_today, {'trigger': trigger, 'accepted': ok, 'reason': '' if ok else _note(reply.get('reason', '')),
                                                              'advice_text': advice, 'uses_left': (reply.get('data') or {}).get('uses_left_in_episode')})
        self.stats['advisor_calls'] += 1 if ok else 0
        if ok:
            self._advice = advice

    def _maybe_ask_after_bad_run(self, view):
        if self.advisor is not None and self.bad_run >= BAD_RUN_TO_ASK:
            self.bad_run = 0
            self._ask_advisor('two_bad_in_a_row', view)

    def _capped(self):
        return self.max_requests is not None and self.stats['model_requests'] >= self.max_requests

    def _count_prompt(self, prompt):
        """Size of each decision message, so a rehearsal can report input size per game (the full harness used 5.3 times the input of plain Pi in the small test)."""
        self.stats['prompt_chars'] += len(prompt)
        self.stats['max_prompt_chars'] = max(self.stats['max_prompt_chars'], len(prompt))

    def _take_advice(self):
        advice, self._advice = self._advice, None
        return ['Advice from a stronger model (text only; you decide): %s' % advice] if advice else []

    # ---- the plan gate (spec 4.6)
    def _plan_turn(self, why, view, kind):
        """Turns until a plan is kept or the day's bad proposals are used up. True when a plan was kept. A plan turn plays nothing."""
        notes = []
        st = view.get('state') if isinstance(view.get('state'), dict) else {}
        facts = hmg.canonical({k: st.get(k) for k in ('orders', 'lots', 'notices', 'signals', 'commitments') if st.get(k)})
        menu = frozenset({'plan'})
        while self.bad_today < self.bad_per_day and self.turns_today < MAX_TURNS_PER_DAY and not self._capped():
            self.turns_today += 1
            turn = self.turns_today
            self.stats['turns'] += 1
            self.log.emit('turn_start', self.day, turn, {'decision': 'plan', 'menu': ['plan']})
            prompt = PLAN_TEMPLATE.format(day=_clock(view).get('current_day'), horizon=_clock(view).get('horizon_days'), why=why, facts=facts,
                                          notes=''.join('Note: %s\n' % n for n in notes))
            self._ledger_start(view, prompt)
            self._turn_before, self._turn_move, self._turn_args, self._turn_reason = view, None, {}, ''
            self._count_prompt(prompt)
            reply = self.model.ask(TurnRequest(self.day, turn, 'plan', menu, prompt, view))
            self.requests_today += reply.requests
            self.stats['model_requests'] += reply.requests
            if reply.requests > REQUESTS_PER_TURN or self.requests_today > REQUESTS_PER_DAY:
                notes = [self._bad(mv.REQUEST_CAP, 'too many requests this turn or day', turn)]
                continue
            if reply.arguments is None:
                notes = [self._bad(mv.CUT_REPLY if reply.cut else mv.NO_PROPOSAL, 'call propose_move once with move plan', turn)]
                continue
            parsed = mv.parse_proposal(reply.arguments)
            if isinstance(parsed, mv.BadProposal):
                notes = [self._bad(parsed.code, parsed.detail, turn)]
                continue
            self._turn_move, self._turn_reason = parsed.move.kind, parsed.reason
            self.log.emit('proposal', self.day, turn, {'move': parsed.move.kind, 'arguments': {}, 'reason_model_written': parsed.reason})
            bad = mv.in_menu(parsed.move, menu)
            if bad is not None:
                notes = [self._bad(bad.code, bad.detail, turn)]
                continue
            self.plan_text, self.plan_version = parsed.move.text[:MAX_PLAN_CHARS], self.plan_version + 1
            self.replans += 1 if kind == 'replan' else 0
            self._sig = plan_signature(view)
            self.log.emit('plan', self.day, turn, {'version': self.plan_version, 'kind': kind, 'why': why, 'text_model_written': self.plan_text})
            self.bad_run = 0
            self._ledger_turn(turn, 'planned')
            if kind == 'first':
                self._ask_advisor('plan_review', view)
            return True
        return False

    def _gate(self, view):
        """Called at the start of each day. False only when the first plan could not be obtained: the episode then stops with nothing played."""
        if self.plan_version == 0:
            kept = self._plan_turn('This is the start of the episode.', view, 'first')
            self.bad_today = 0 if kept else self.bad_today
            return kept
        why = replan_reason(self._sig, plan_signature(view)) if self._sig is not None else None
        if why and self.replans < MAX_REPLANS:
            if not self._plan_turn('The plan needs rewriting: %s.' % why, view, 'replan'):
                self.bad_today = 0          # a failed replan keeps the old plan and does not cost the day its moves
            else:
                self.bad_today = 0
        return True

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
        before = self._view()
        self._ledger_start(before, '')
        self._turn_before, self._turn_move, self._turn_args, self._turn_reason = before, 'end_day', {}, ''
        tool, args = mv.to_world_call(mv.EndDay(), 'v1-d%s-fb' % self.day)
        self._play(tool, args, turn)
        self._ledger_turn(turn, 'fallback', fallback={'why': why})

    # ---- the episode
    def run(self):
        self.log.emit('run_start', None, None, {'bad_per_day': self.bad_per_day, 'requests_per_turn': REQUESTS_PER_TURN,
                                                'requests_per_day': REQUESTS_PER_DAY, 'max_turns_per_day': MAX_TURNS_PER_DAY})
        guard = 0
        while True:
            guard += 1
            view = self._view()
            if _clock(view).get('phase') != 'action':
                self.stop = 'complete'
                break
            if guard > 100000:
                self.stop = 'loop_guard'
                break
            day = _clock(view).get('current_day')
            if day != self.day:
                self._new_day(day)
                if self.plan_gate and not self._gate(view):
                    self.stop = 'no_plan'
                    break
            closed = False
            while not closed and self.bad_today < self.bad_per_day and self.turns_today < MAX_TURNS_PER_DAY and not self._capped():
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
                view = self._view()
                self.manager.note_decision_done(d, view)
                if _clock(view).get('phase') != 'action':
                    closed = True
            if self._capped() and _clock(view).get('phase') == 'action':
                self.stop = 'request_cap'        # nothing more is asked and nothing more is played; the game stays unfinished, as the shim's refusal leaves the basic arm's
                self.log.emit('day_end', self.day, self.turns_today, {'bad_today': self.bad_today, 'requests_today': self.requests_today})
                break
            if not closed and _clock(view).get('phase') == 'action' and _clock(view).get('current_day') == self.day:
                self._fallback('bad proposals' if self.bad_today >= self.bad_per_day else 'no legal move closed the day')
            self.log.emit('day_end', self.day, self.turns_today, {'bad_today': self.bad_today, 'requests_today': self.requests_today})
        self.log.emit('stop', self.day, self.turns_today, {'why': self.stop})
        if self.ledger is not None:
            self.ledger.end(self.stop)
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
