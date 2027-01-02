"""The one typed move of the next harness version (spec docs/harness-next-version-spec.md, 4.2). Pure: no model, no world, no network.

The model is given no tool that changes the world. It can only propose ONE move per turn through the tool `propose_move`, and only the
manager plays it. This module is the boundary: `parse_proposal` turns the raw arguments of that tool into a frozen closed type, or into a
`BadProposal` with a fixed reason code. Nothing downstream ever sees raw model text. The free `reason` field is kept for the log only and
never goes to the world, the adviser or a later prompt.

A move is one of: `Buy(choice, quantity)`, `Release(quantity)`, `EndDay()`, `Pass()`, `Confirm()`, `Plan(text)`. `Plan` is legal only on a plan turn (the first turn of an episode and the replan turns the manager opens, spec 4.6). `EndDay` is one day only (the v0.9 `days`
argument is not offered to the model). `Pass` means nothing to do for this decision. `Confirm` answers a preview.
Each turn has a menu, the move kinds that are legal now; a move outside the menu is a bad proposal.
All business numbers are PROVISIONAL, needs practitioner value.
"""
from dataclasses import dataclass

TOOL_NAME = 'propose_move'
KINDS = ('buy', 'release', 'end_day', 'pass', 'confirm', 'plan')
CHOICES = ('expedite', 'alternate')
MAX_QUANTITY = 1000000
MAX_REASON_CHARS = 200
ALLOWED_KEYS = ('move', 'choice', 'quantity', 'reason', 'text')
PLAN_MAX_WORDS = 120
PLAN_MAX_CHARS = 1200

# bad proposal codes (fixed; a code never echoes the model's text)
NOT_AN_OBJECT, UNKNOWN_FIELD, BAD_MOVE, MISSING_FIELD, EXTRA_FIELD, BAD_CHOICE, BAD_QUANTITY, BAD_REASON, BAD_TEXT, NOT_IN_MENU, NO_PROPOSAL, CUT_REPLY, \
    REQUEST_CAP, BLOCKED = ('not_an_object', 'unknown_field', 'bad_move', 'missing_field', 'extra_field', 'bad_choice', 'bad_quantity',
                            'bad_reason', 'bad_text', 'not_in_menu', 'no_proposal', 'cut_reply', 'request_cap', 'blocked')
CODES = (NOT_AN_OBJECT, UNKNOWN_FIELD, BAD_MOVE, MISSING_FIELD, EXTRA_FIELD, BAD_CHOICE, BAD_QUANTITY, BAD_REASON, BAD_TEXT, NOT_IN_MENU, NO_PROPOSAL,
         CUT_REPLY, REQUEST_CAP, BLOCKED)


@dataclass(frozen=True)
class Buy:
    choice: str
    quantity: int
    kind = 'buy'


@dataclass(frozen=True)
class Release:
    quantity: int
    kind = 'release'


@dataclass(frozen=True)
class EndDay:
    kind = 'end_day'


@dataclass(frozen=True)
class Pass:
    kind = 'pass'


@dataclass(frozen=True)
class Confirm:
    kind = 'confirm'


@dataclass(frozen=True)
class Plan:
    text: str
    kind = 'plan'


@dataclass(frozen=True)
class BadProposal:
    code: str
    detail: str = ''          # a fixed phrase, never the model's text


@dataclass(frozen=True)
class Proposal:
    """A parsed proposal: the move, and the reason text (log only, at most MAX_REASON_CHARS, never sent anywhere else)."""
    move: object
    reason: str = ''


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def parse_proposal(arguments):
    """The raw arguments of `propose_move` as a `Proposal`, or a `BadProposal`. Never raises, whatever the input."""
    if not isinstance(arguments, dict):
        return BadProposal(NOT_AN_OBJECT, 'the arguments are not an object')
    for key in arguments:
        if not isinstance(key, str) or key not in ALLOWED_KEYS:
            return BadProposal(UNKNOWN_FIELD, 'only move, choice, quantity and reason are accepted')
    kind = arguments.get('move')
    if not isinstance(kind, str) or kind not in KINDS:
        return BadProposal(BAD_MOVE, 'move must be one of %s' % ', '.join(KINDS))
    reason = arguments.get('reason', '')
    if not isinstance(reason, str):
        return BadProposal(BAD_REASON, 'reason is text')
    reason = reason[:MAX_REASON_CHARS]          # free text for the record only: too long is cut, never a reason to refuse a move (trial 7a0e4844590b lost 60 requests to it)
    if kind == 'plan':
        text = arguments.get('text')
        if 'choice' in arguments or 'quantity' in arguments:
            return BadProposal(EXTRA_FIELD, 'plan takes only text')
        if not isinstance(text, str) or not text.strip():
            return BadProposal(BAD_TEXT, 'plan needs text, about %d words' % PLAN_MAX_WORDS)
        words = text.split()[:PLAN_MAX_WORDS]          # a long plan is cut, not refused
        return Proposal(Plan(' '.join(words)[:PLAN_MAX_CHARS]), reason)
    if 'text' in arguments:
        return BadProposal(EXTRA_FIELD, '%s takes no text' % kind)
    needs_choice, needs_quantity = kind == 'buy', kind in ('buy', 'release')
    has_choice, has_quantity = 'choice' in arguments, 'quantity' in arguments
    if needs_choice and not has_choice or needs_quantity and not has_quantity:
        return BadProposal(MISSING_FIELD, '%s needs %s' % (kind, 'choice and quantity' if needs_choice else 'quantity'))
    if has_choice and not needs_choice or has_quantity and not needs_quantity:
        return BadProposal(EXTRA_FIELD, '%s takes no %s' % (kind, 'choice or quantity' if not needs_quantity else 'choice'))
    if needs_choice:
        choice = arguments['choice']
        if not isinstance(choice, str) or choice not in CHOICES:
            return BadProposal(BAD_CHOICE, 'choice must be expedite or alternate')
    if needs_quantity:
        quantity = arguments['quantity']
        if not _whole(quantity) or not 1 <= quantity <= MAX_QUANTITY:
            return BadProposal(BAD_QUANTITY, 'quantity must be a whole number from 1 to %d' % MAX_QUANTITY)
    move = {'buy': lambda: Buy(arguments['choice'], arguments['quantity']), 'release': lambda: Release(arguments['quantity']),
            'end_day': EndDay, 'pass': Pass, 'confirm': Confirm}[kind]()
    return Proposal(move, reason)


def in_menu(move, menu):
    """A `BadProposal` when the move kind is not in this turn's menu, else None."""
    if move.kind not in menu:
        return BadProposal(NOT_IN_MENU, 'this turn allows: %s' % ', '.join(sorted(menu)))
    return None


def to_world_call(move, action_id):
    """(tool, arguments) for the manager's play of a move. `pass` and `confirm` change nothing and have no call (None)."""
    if not isinstance(action_id, str) or not action_id:
        raise ValueError('a play needs an action_id')
    if move.kind == 'buy':
        return 'commit_recovery', {'choice': move.choice, 'quantity': move.quantity, 'action_id': action_id}
    if move.kind == 'release':
        return 'release_production', {'quantity': move.quantity, 'action_id': action_id}
    if move.kind == 'end_day':
        return 'advance_day', {'days': 1, 'action_id': action_id}
    return None


WORLD_TOOL_TO_KIND = {'commit_recovery': 'buy', 'release_production': 'release', 'advance_day': 'end_day'}


def menu_for_tools(allowed_tools):
    """The menu of a decision whose allowed tools are given (the decision list's `allowed_tools`): the move kinds of its play tools, plus pass.
    A decision that allows `advance_day` is the end-of-day decision: it allows only end_day."""
    kinds = {WORLD_TOOL_TO_KIND[t] for t in allowed_tools if t in WORLD_TOOL_TO_KIND}
    if kinds == {'end_day'}:
        return frozenset(kinds)
    return frozenset(kinds | {'pass'})
