"""The check before each action (issue #59, design 5.7 and 5.8): fixed code, no model, reads only the visible view.

`check_action(view, tool, arguments)` returns None when the call may go to the world, or a `Block` with a rule id and a reason that
names only visible facts. It mirrors the rules the world states to the agent (quantities, the offer window, the unit limit, the
recovery budget, one release a day, capacity, material on hand, open demand); the world's own refusal stays in force behind it and
the world's independent checker still marks the run. This is a kind of help: it can raise the visible score by hiding errors, so
it is ALWAYS a labelled arm (switch `hooks_before`, off by default) and every block is counted and reported apart from the
checker's invalid actions (`BlockedLog`, a file of its own; nothing here touches the world's record).

Retry limit (a design choice of this stage, PROVISIONAL): a blocked call that is sent again unchanged on the same day is blocked
again up to `limit` more times; after `limit + 1` blocks the next identical call is passed to the world, which refuses it and counts
it as an invalid action as usual. So the check can never trap an agent, and a persistent error still shows up in the checker.

No import of the world, runner or checker (an AST test enforces it).
"""
import json
from collections import Counter
from pathlib import Path

from . import harness_domain as hd

BLOCKED_FILE = 'blocked_attempts.jsonl'
ACTION_TOOLS = ('commit_recovery', 'release_production', 'advance_day')
RULES = ('episode_over', 'action_id_invalid', 'no_signal_yet', 'unknown_choice', 'quantity_not_whole_positive', 'offer_closed_today',
         'above_max_units', 'over_budget', 'same_purchase_today', 'already_released_today', 'above_capacity', 'above_components_on_hand',
         'above_open_demand')
LIMITS = (0, 1, 2)
DEFAULT_LIMIT = 1


class Block:
    def __init__(self, rule, reason):
        self.rule, self.reason = rule, reason

    def as_dict(self):
        return {'rule': self.rule, 'reason': self.reason}


def _whole_positive(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def check_action(view, tool, arguments):
    """None to allow, a Block to refuse. Calls it does not understand (another tool, extra or missing arguments, a view it cannot
    read) are NOT blocked here: the world refuses them as before, so a bug in this check can never hide a call from the world."""
    if tool not in ACTION_TOOLS or not isinstance(arguments, dict):
        return None
    try:
        ds = hd.domain_state(view)
    except hd.DomainError:
        return None
    if ds['phase'] != 'action':
        return Block('episode_over', 'the episode is over; no more actions are taken')
    args = dict(arguments)
    action_id = args.pop('action_id', None)
    if 'action_id' in arguments and (not isinstance(action_id, str) or not action_id or action_id.startswith('auto-')):
        return Block('action_id_invalid', 'action_id must be a non-empty text that does not start with auto-')
    if tool == 'advance_day':
        return None
    if tool == 'commit_recovery':
        return _commit(ds, args, action_id)
    return _release(ds, args)


def _commit(ds, args, action_id):
    if set(args) - {'choice', 'quantity'}:
        return None
    choice, quantity = args.get('choice'), args.get('quantity')
    if not ds['alert_visible']:
        return Block('no_signal_yet', 'recovery can be bought only after a possible-delay signal or a firm notice is visible')
    if choice not in ('expedite', 'alternate'):
        return Block('unknown_choice', 'choice must be expedite or alternate')
    if not _whole_positive(quantity):
        return Block('quantity_not_whole_positive', 'quantity must be a whole number above zero')
    offer = ds['offers'][choice]
    if offer is None:
        return Block('offer_closed_today', 'there is no %s offer open today' % choice)
    if quantity > offer['max_units']:
        return Block('above_max_units', 'quantity %d is above the %d units available for %s today' % (quantity, offer['max_units'], choice))
    cost = quantity * offer['unit_cost']
    if cost > ds['budget']['remaining']:
        return Block('over_budget', 'this purchase costs %d USD but %d USD of the recovery budget remain' % (cost, ds['budget']['remaining']))
    if action_id is None and any(c['day'] == ds['day'] and c['choice'] == choice and c['quantity'] == quantity and
                                 c['commit_id'].startswith('auto-') for c in ds['commitments']):
        return Block('same_purchase_today', 'the same purchase was already made today; send a distinct action_id to buy it again on purpose')
    return None


def _release(ds, args):
    if set(args) - {'quantity'}:
        return None
    quantity = args.get('quantity')
    if ds['scheduled_production'] is not None:
        return Block('already_released_today', 'production was already released today (once per day)')
    if not _whole_positive(quantity):
        return Block('quantity_not_whole_positive', 'quantity must be a whole number above zero; to produce nothing, advance the day')
    if quantity > ds['capacity']:
        return Block('above_capacity', 'quantity %d is above the daily capacity of %d' % (quantity, ds['capacity']))
    if quantity > ds['inventory']['components']:
        return Block('above_components_on_hand', 'quantity %d is above the %d components on hand' % (quantity, ds['inventory']['components']))
    if quantity + ds['inventory']['finished'] > ds['open_demand']:
        return Block('above_open_demand', 'quantity %d plus %d finished goods on hand is above the open demand of %d'
                     % (quantity, ds['inventory']['finished'], ds['open_demand']))
    return None


def signature(day, tool, arguments):
    return json.dumps([day, tool, arguments], sort_keys=True, separators=(',', ':'), default=repr)


class BlockedLog:
    """Blocked attempts, kept in a file of their own so they are never mixed with the checker's invalid actions. The file is the
    only state: after a restart the same call gets the same answer. Holds only the call, the rule and the visible reason."""

    def __init__(self, directory, limit=DEFAULT_LIMIT):
        if limit not in LIMITS:
            raise ValueError('limit must be 0, 1 or 2')
        self.limit = limit
        self.path = Path(directory) / BLOCKED_FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def records(self):
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding='utf-8').splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out

    def decide(self, view, tool, arguments):
        """('allow', None), ('block', Block, n) or ('pass', Block, n): n counts the blocks of this exact call today, this one included.
        'pass' is a call the check would block but has already blocked `limit + 1` times: it goes to the world."""
        block = check_action(view, tool, arguments)
        if block is None:
            return 'allow', None, 0
        try:
            day = view['state']['day']
        except (KeyError, TypeError):
            day = None
        sig = signature(day, tool, arguments)
        earlier = sum(1 for r in self.records() if r['signature'] == sig and not r['passed_through'])
        if earlier >= self.limit + 1:
            self._append(sig, day, tool, arguments, block, earlier, True)
            return 'pass', block, earlier
        self._append(sig, day, tool, arguments, block, earlier + 1, False)
        return 'block', block, earlier + 1

    def _append(self, sig, day, tool, arguments, block, n, passed):
        record = {'signature': sig, 'day': day, 'tool': tool, 'arguments': arguments, 'rule': block.rule, 'reason': block.reason,
                  'n': n, 'passed_through': passed}
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(record, sort_keys=True, default=repr) + '\n')
            f.flush()

    def summary(self):
        recs = self.records()
        return {'blocked': sum(1 for r in recs if not r['passed_through']), 'passed_through': sum(1 for r in recs if r['passed_through']),
                'by_rule': dict(Counter(r['rule'] for r in recs if not r['passed_through'])), 'limit': self.limit,
                'note': 'blocked calls never reached the world; they are NOT in the checker\'s invalid-action count'}
