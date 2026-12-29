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
import hashlib
import json
from collections import Counter
from pathlib import Path

from . import harness_domain as hd

BLOCKED_FILE = 'blocked_attempts.jsonl'
FAULTS_FILE = 'check_faults.jsonl'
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


def _n(value):
    """A number for a reason text, never a huge one: the reason must not echo a caller's 4000-digit input."""
    return str(value) if isinstance(value, int) and abs(value) < 10 ** 12 else 'a very large number'


def _whole_positive(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def check_action(view, tool, arguments, on_fault=None):
    """The verdict of `_check`, except that a bug in the check (any exception) never blocks: the call goes to the world. The fault is
    not silent: `on_fault(exception type name)` is called, so a caller can count it and the arm is not labelled as working when it is not."""
    try:
        return _check(view, tool, arguments)
    except Exception as exc:    # noqa: BLE001 - a broken check must fail open, so it can never hide a call from the world
        if on_fault is not None:
            on_fault(type(exc).__name__)
        return None


def _check(view, tool, arguments):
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
    if action_id is not None and (not isinstance(action_id, str) or not action_id):
        return Block('action_id_invalid', 'action_id must be a non-empty text')
    if tool == 'commit_recovery' and isinstance(action_id, str) and action_id.startswith('auto-'):
        return Block('action_id_invalid', 'the action_id prefix auto- is reserved')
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
        return Block('above_max_units', 'quantity %s is above the %d units available for %s today' % (_n(quantity), offer['max_units'], choice))
    cost = quantity * offer['unit_cost']
    if cost > ds['budget']['remaining']:
        return Block('over_budget', 'this purchase costs %s USD but %d USD of the recovery budget remain' % (_n(cost), ds['budget']['remaining']))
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
        return Block('above_capacity', 'quantity %s is above the daily capacity of %d' % (_n(quantity), ds['capacity']))
    if quantity > ds['inventory']['components']:
        return Block('above_components_on_hand', 'quantity %s is above the %d components on hand' % (_n(quantity), ds['inventory']['components']))
    if quantity + ds['inventory']['finished'] > ds['open_demand']:
        return Block('above_open_demand', 'quantity %s plus %d finished goods on hand is above the open demand of %d'
                     % (_n(quantity), ds['inventory']['finished'], ds['open_demand']))
    return None


def signature(day, tool, arguments):
    """A short stable key of one call on one day (the call itself may be huge)."""
    text = json.dumps([day, tool, arguments], sort_keys=True, separators=(',', ':'), default=repr)
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


def _short(arguments):
    text = json.dumps(arguments, sort_keys=True, default=repr)
    return arguments if len(text) <= 500 else {'truncated': text[:500], 'length': len(text)}


class BlockedLog:
    """Blocked attempts, kept in a file of their own so they are never mixed with the checker's invalid actions. The file is the
    only state: after a restart the same call gets the same answer. Holds only the call, the rule and the visible reason. One server
    per directory: the count is held in memory from the file at start, so two live servers on one directory would each count alone."""

    def __init__(self, directory, limit=DEFAULT_LIMIT):
        if limit not in LIMITS:
            raise ValueError('limit must be 0, 1 or 2')
        self.limit = limit
        self.path = Path(directory) / BLOCKED_FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._counts = Counter(r['signature'] for r in self.records() if not r['passed_through'])     # the file stays the only state

    def records(self):
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding='utf-8').splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError:       # a line torn by a kill in the middle of a write: that block was never answered, so skip it
                    continue
        return out

    def _fault(self, name):
        with open(self.path.parent / FAULTS_FILE, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'fault': name}) + '\n')

    def faults(self):
        path = self.path.parent / FAULTS_FILE
        return sum(1 for line in path.read_text(encoding='utf-8').splitlines() if line.strip()) if path.exists() else 0

    def decide(self, view, tool, arguments):
        """('allow', None), ('block', Block, n) or ('pass', Block, n): n counts the blocks of this exact call today, this one included.
        'pass' is a call the check would block but has already blocked `limit + 1` times: it goes to the world."""
        block = check_action(view, tool, arguments, self._fault)
        if block is None:
            return 'allow', None, 0
        try:
            day = view['state']['day']
        except (KeyError, TypeError):
            day = None
        sig = signature(day, tool, arguments)
        earlier = self._counts[sig]
        if earlier >= self.limit + 1:
            self._append(sig, day, tool, arguments, block, earlier, True)
            return 'pass', block, earlier
        self._append(sig, day, tool, arguments, block, earlier + 1, False)
        return 'block', block, earlier + 1

    def _append(self, sig, day, tool, arguments, block, n, passed):
        if not passed:
            self._counts[sig] += 1
        record = {'signature': sig, 'day': day, 'tool': tool, 'arguments': _short(arguments), 'rule': block.rule, 'reason': block.reason,
                  'n': n, 'passed_through': passed}
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(record, sort_keys=True, default=repr) + '\n')
            f.flush()

    def summary(self):
        recs = self.records()
        return {'blocked': sum(1 for r in recs if not r['passed_through']), 'passed_through': sum(1 for r in recs if r['passed_through']),
                'by_rule': dict(Counter(r['rule'] for r in recs if not r['passed_through'])), 'limit': self.limit,
                'check_faults': self.faults(),
                'note': 'blocked calls never reached the world; they are NOT in the checker\'s invalid-action count'}
