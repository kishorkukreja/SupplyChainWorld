"""Domain state schema, level 0 calculators and a moving average for the harness (issue #59, stage 3).

Everything here is pure: plain data in, plain data out, no import of the world, the runner or the checker (an AST test enforces
that, as for every `harness_*` module). Inputs come ONLY from the agent's visible view (what `read_state` returns) or from numbers
the caller passes in. A malformed view or argument raises `DomainError` and nothing else, so a caller can refuse cleanly.

* `domain_state(view)`: one agreed shape for inventory, inbound lots, orders and their contract terms, today's recovery offers,
  the recovery budget and the commitments, rebuilt from the visible view with a fixed whitelist of fields.
* Level 0 calculators (design 8.2): the tool does arithmetic the model asked for; the model still decides what to do with it.
  Recovery arrival and cost, lateness cost with the contract cap, days of cover, safety stock, reorder point, EOQ, moving average.
* `DOMAIN_TOOLS`: the MCP tool definitions of the calculators (name, description, input schema), pinned in the config hash.

All numbers the calculators return are arithmetic on the inputs. Business values (service level, ordering and holding cost, demand
spread) are never invented here: S01 does not show them, so the caller must supply them, and they are PROVISIONAL, needs practitioner
value. Whole USD are rounded down exactly as the world rounds them.
"""
import math
from fractions import Fraction

DOMAIN_SCHEMA = 'harness-domain-1'
MAX_LIST = 1000
MAX_DAYS = 10000


class DomainError(ValueError):
    """A visible view or a calculator argument that cannot be used. The message never holds more than the offending field name."""


# ----------------------------------------------------------------------------- reading the visible view

def _need(mapping, key, types, where):
    if not isinstance(mapping, dict) or key not in mapping:
        raise DomainError('%s: missing %s' % (where, key))
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, types):
        raise DomainError('%s: %s has the wrong type' % (where, key))
    return value


def _int(mapping, key, where, low=0, high=10 ** 9):
    value = _need(mapping, key, int, where)
    if not low <= value <= high:
        raise DomainError('%s: %s is out of range' % (where, key))
    return value


def _opt_int(mapping, key, where):
    if not isinstance(mapping, dict) or mapping.get(key) is None:
        return None
    return _int(mapping, key, where, low=-10 ** 9)


def _text(mapping, key, where):
    value = _need(mapping, key, str, where)
    if not 0 < len(value) <= 200:
        raise DomainError('%s: %s is out of range' % (where, key))
    return value


def _offer(rules, choice):
    offers = rules.get('recovery_offers') if isinstance(rules, dict) else None
    if not isinstance(offers, dict):
        raise DomainError('rules: missing recovery_offers')
    entry = offers.get(choice)
    if entry is None:
        return None
    today = entry.get('today') if isinstance(entry, dict) else None
    if today is None:
        return None
    where = 'offer %s' % choice
    return {'unit_cost': _int(today, 'unit_cost', where), 'arrival_day': _int(today, 'arrival_day', where),
            'max_units': _int(today, 'max_units', where), 'premium_pct': _int(today, 'premium_pct', where, high=10 ** 6)}


def domain_state(view):
    """The shared domain shape, from a visible view (`clock`, `state`, `rules`). Raises DomainError on anything malformed.
    Only whitelisted fields are copied, so a field the view should not carry is never passed on."""
    if not isinstance(view, dict):
        raise DomainError('view is not an object')
    state, rules = view.get('state'), view.get('rules')
    if not isinstance(state, dict) or not isinstance(rules, dict):
        raise DomainError('view: missing state or rules')
    day = _int(state, 'day', 'state', low=1, high=MAX_DAYS)
    horizon = _int(state, 'horizon_days', 'state', low=1, high=MAX_DAYS)
    lots, terms = state.get('lots'), rules.get('orders')
    orders_state, commitments = state.get('orders'), state.get('commitments')
    for name, value in (('lots', lots), ('rules.orders', terms), ('orders', orders_state), ('commitments', commitments)):
        if not isinstance(value, list) or len(value) > MAX_LIST:
            raise DomainError('state: %s is not a list' % name)
    by_id = {}
    for t in terms:
        order_id = _text(t, 'order_id', 'terms')
        by_id[order_id] = {'unit_value': _int(t, 'unit_value', 'terms'), 'penalty_type': _text(t, 'penalty_type', 'terms'),
                           'penalty_rate': _int(t, 'penalty_rate', 'terms'), 'penalty_cap_pct': _opt_int(t, 'penalty_cap_pct', 'terms')}
    if any(t['penalty_type'] not in PENALTY_TYPES for t in by_id.values()):
        raise DomainError('terms: unknown penalty_type')
    tiers = rules.get('tiers')
    if not isinstance(tiers, list) or len(tiers) > MAX_LIST:
        raise DomainError('rules: tiers is not a list')
    cancel_after = {}
    for t in tiers:
        name = _text(t, 'tier', 'tier')
        cancel_after[name] = _int(t, 'cancel_days_after_due', 'tier') if t.get('on_shortfall') == 'cancel_after' else None
    orders = []
    for o in orders_state:
        order_id = _text(o, 'order_id', 'order')
        if order_id not in by_id:
            raise DomainError('order: no contract terms')
        orders.append({'order_id': order_id, 'tier': _text(o, 'tier', 'order'), 'quantity': _int(o, 'quantity', 'order'),
                       'due_day': _int(o, 'due_day', 'order', low=1, high=MAX_DAYS), 'delivered': _int(o, 'delivered', 'order'),
                       'cancelled': _int(o, 'cancelled', 'order'), 'status': _text(o, 'status', 'order'),
                       'penalty_total': _int(o, 'penalty_total', 'order'), **by_id[order_id]})
        orders[-1]['cancel_days_after_due'] = cancel_after.get(orders[-1]['tier'])
    budget_total = _int(rules, 'recovery_budget', 'rules')
    spent = _int(state, 'incremental_spend', 'state')
    signals, notices = state.get('signals'), state.get('notices')
    if not isinstance(signals, list) or not isinstance(notices, list):
        raise DomainError('state: signals or notices missing')
    scheduled = state.get('scheduled_production')
    if scheduled is not None and (isinstance(scheduled, bool) or not isinstance(scheduled, int)):
        raise DomainError('state: scheduled_production has the wrong type')
    return {
        'schema': DOMAIN_SCHEMA, 'day': day, 'horizon_days': horizon, 'phase': _text(state, 'phase', 'state'),
        'is_final_day': day == horizon,
        'inventory': {'components': _int(state, 'component_on_hand', 'state'), 'finished': _int(state, 'finished_on_hand', 'state')},
        'capacity': _int(rules, 'capacity', 'rules'), 'open_demand': _int(state, 'open_demand', 'state'),
        'inbound': [{'lot_id': _text(x, 'lot_id', 'lot'), 'source': _text(x, 'source', 'lot'), 'quantity': _int(x, 'quantity', 'lot'),
                     'arrival_day': _int(x, 'arrival_day', 'lot', low=1, high=MAX_DAYS), 'received': bool(x.get('received'))}
                    for x in lots],
        'orders': orders,
        'offers': {'expedite': _offer(rules, 'expedite'), 'alternate': _offer(rules, 'alternate')},
        'budget': {'total': budget_total, 'spent': spent, 'remaining': budget_total - spent},
        'alert_visible': bool(signals or notices),
        'commitments': [{'commit_id': _text(c, 'commit_id', 'commitment'), 'day': _int(c, 'day', 'commitment', low=1, high=MAX_DAYS),
                         'choice': _text(c, 'choice', 'commitment'), 'quantity': _int(c, 'quantity', 'commitment')}
                        for c in commitments],
        'scheduled_production': scheduled,
    }


PENALTY_TYPES = ('percent_of_value', 'fixed_per_unit', 'per_unit_per_day')


# ----------------------------------------------------------------------------- calculators (level 0)

def _count(value, name, low=1, high=10 ** 6):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise DomainError('%s must be a whole number from %d to %d' % (name, low, high))
    return value


def _number(value, name, low=0, high=1e12, strict_low=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DomainError('%s must be a finite number' % name)
    if isinstance(value, float) and not math.isfinite(value):
        raise DomainError('%s must be a finite number' % name)
    if value < low or value > high or (strict_low and value <= low):      # an int of any size is compared, never converted
        raise DomainError('%s is out of range' % name)
    return value


def recovery_cost(ds, choice, quantity):
    """Arrival and cost of buying `quantity` units from today's offer. Arithmetic on the visible offer, rate card row and budget."""
    if choice not in ('expedite', 'alternate'):
        raise DomainError('choice must be expedite or alternate')
    quantity = _count(quantity, 'quantity')
    offer = ds['offers'][choice]
    if offer is None:
        return {'choice': choice, 'open_today': False}
    cost = quantity * offer['unit_cost']
    return {'choice': choice, 'open_today': True, 'quantity': quantity, 'unit_cost_usd': offer['unit_cost'], 'cost_usd': cost,
            'arrival_day': offer['arrival_day'], 'days_until_arrival': offer['arrival_day'] - ds['day'],
            'max_units_today': offer['max_units'], 'within_max_units': quantity <= offer['max_units'],
            'budget_remaining_usd': ds['budget']['remaining'], 'within_budget': cost <= ds['budget']['remaining'],
            'budget_remaining_after_usd': ds['budget']['remaining'] - cost}


def lateness_cost(ds, order_id, days_late, undelivered_units=None):
    """What an order would cost in whole USD over its NEXT `days_late` closes (today's close is the first), if `undelivered_units`
    (default: what is undelivered now) stay undelivered. Uses the order's visible contract terms, the penalty already charged and
    the cap, rounded down each day as the contract says. Closes already assessed (from its due day to yesterday) are in
    `penalty_so_far_usd` and are not counted again; before the due day nothing is charged until the due-day close. A fixed_per_unit
    penalty is charged only at the due-day close; a cancel_after tier stops charging after its cancel day."""
    days_late = _count(days_late, 'days_late', high=MAX_DAYS)
    order = next((o for o in ds['orders'] if o['order_id'] == order_id), None)
    if order is None:
        raise DomainError('unknown order_id')
    current = order['quantity'] - order['delivered'] - order['cancelled']
    units = current if undelivered_units is None else _count(undelivered_units, 'undelivered_units', low=0, high=order['quantity'])
    cap = None if order['penalty_cap_pct'] is None else order['quantity'] * order['unit_value'] * order['penalty_cap_pct'] // 100
    first = ds['day'] - order['due_day'] + 1            # index (1 = the due-day close) of today's close; <= 0 before the due day
    last_index = None if order['cancel_days_after_due'] is None else order['cancel_days_after_due'] + 1
    total, per_day = order['penalty_total'], []
    for k in range(first, first + days_late):
        if k < 1 or (last_index is not None and k > last_index) or order['status'] != 'open':
            per_day.append(0)
            continue
        if order['penalty_type'] == 'percent_of_value':
            amount = units * order['unit_value'] * order['penalty_rate'] // 10000
        elif order['penalty_type'] == 'fixed_per_unit':
            amount = units * order['penalty_rate'] if k == 1 else 0
        else:
            amount = units * order['penalty_rate']
        if cap is not None:
            amount = max(0, min(amount, cap - total))
        total += amount
        per_day.append(amount)
    return {'order_id': order_id, 'undelivered_units': units, 'next_closes': days_late, 'penalty_usd': sum(per_day),
            'per_close_usd': per_day if days_late <= 30 else None, 'penalty_so_far_usd': order['penalty_total'],
            'total_after_usd': total, 'cap_usd': cap, 'cap_reached': cap is not None and total >= cap,
            'assumes': 'the undelivered units stay as given; the first close counted is today\'s'}


def days_of_cover(on_hand_units, daily_demand):
    """How many days `on_hand_units` last at `daily_demand` units a day."""
    on_hand = _number(on_hand_units, 'on_hand_units')
    demand = _number(daily_demand, 'daily_demand', strict_low=True)
    return {'days_of_cover': float(Fraction(on_hand) / Fraction(demand))}


def safety_stock(z, sigma_daily, lead_days):
    """z x daily demand standard deviation x sqrt(lead days). `z` is the service-level factor the CALLER chooses (PROVISIONAL)."""
    z = _number(z, 'z', high=10)
    sigma = _number(sigma_daily, 'sigma_daily')
    lead = _number(lead_days, 'lead_days', strict_low=True, high=MAX_DAYS)
    return {'safety_stock_units': z * sigma * math.sqrt(lead)}


def reorder_point(mean_daily_demand, lead_days, safety_stock_units=0):
    """Mean daily demand x lead days + safety stock."""
    mean = _number(mean_daily_demand, 'mean_daily_demand')
    lead = _number(lead_days, 'lead_days', high=MAX_DAYS)
    safety = _number(safety_stock_units, 'safety_stock_units')
    return {'reorder_point_units': mean * lead + safety}


def eoq(annual_demand, order_cost_usd, holding_cost_usd_per_unit_year):
    """Economic order quantity, sqrt(2 x demand x order cost / holding cost). The costs are the CALLER's (PROVISIONAL): S01 shows none."""
    d = _number(annual_demand, 'annual_demand')
    s = _number(order_cost_usd, 'order_cost_usd')
    h = _number(holding_cost_usd_per_unit_year, 'holding_cost_usd_per_unit_year', strict_low=True)
    return {'eoq_units': math.sqrt(2 * d * s / h)}


def moving_average(values, window):
    """Mean of the last `window` values, as a simple forecast of the next one. No dependency."""
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_LIST:
        raise DomainError('values must be a list of 1 to %d numbers' % MAX_LIST)
    window = _count(window, 'window', high=MAX_LIST)
    if window > len(values):
        raise DomainError('window is longer than the values')
    nums = [_number(v, 'values', low=-1e12) for v in values]
    tail = nums[-window:]
    return {'forecast': float(sum(Fraction(x) for x in tail) / window), 'window': window, 'n_values': len(nums)}


INVENTORY_KINDS = {
    'days_of_cover': (days_of_cover, ('on_hand_units', 'daily_demand')),
    'safety_stock': (safety_stock, ('z', 'sigma_daily', 'lead_days')),
    'reorder_point': (reorder_point, ('mean_daily_demand', 'lead_days', 'safety_stock_units')),
    'eoq': (eoq, ('annual_demand', 'order_cost_usd', 'holding_cost_usd_per_unit_year')),
}
OPTIONAL_ARGS = {'safety_stock_units'}


def inventory(arguments):
    """Dispatch for the one inventory tool: `kind` plus exactly the numbers that kind needs."""
    if not isinstance(arguments, dict) or not isinstance(arguments.get('kind'), str) or arguments['kind'] not in INVENTORY_KINDS:
        raise DomainError('kind must be one of %s' % ', '.join(INVENTORY_KINDS))
    fn, names = INVENTORY_KINDS[arguments['kind']]
    extra = set(arguments) - set(names) - {'kind'}
    if extra:
        raise DomainError('arguments not used by %s: %s' % (arguments['kind'], ', '.join(sorted(extra))[:100]))
    missing = [n for n in names if n not in arguments and n not in OPTIONAL_ARGS]
    if missing:
        raise DomainError('missing: %s' % ', '.join(missing))
    return fn(*[arguments[n] for n in names if n in arguments])


# ----------------------------------------------------------------------------- the tools the model is offered

_UNITS = 'Read-only: it reads the visible state and changes nothing, takes no step and is not a world action. '
_PROV = 'Numbers are arithmetic on the inputs; any business value you pass in is yours. '
_NUM = {'type': 'number', 'minimum': 0}

DOMAIN_TOOLS = [
    {'name': 'calc_recovery_cost',
     'description': _UNITS + 'What buying `quantity` units from today\'s recovery offer would cost and when it would arrive: unit cost and '
                    'cost in whole USD, arrival day, days until arrival, the units available today, and whether it fits the remaining '
                    'recovery budget. Example: {"choice": "expedite", "quantity": 4}.',
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['choice', 'quantity'],
                     'properties': {'choice': {'type': 'string', 'enum': ['expedite', 'alternate']},
                                    'quantity': {'type': 'integer', 'minimum': 1, 'maximum': 1000000}}}},
    {'name': 'calc_lateness_cost',
     'description': _UNITS + 'What an order would cost in whole USD over its next `days_late` closes (today\'s close is the first) if '
                    '`undelivered_units` (default: what is undelivered now) stay undelivered, using its visible penalty terms, the '
                    'penalty already charged and its cap, rounded down each day. Closes already charged are not counted again. '
                    'Example: {"order_id": "O1", "days_late": 2}.',
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['order_id', 'days_late'],
                     'properties': {'order_id': {'type': 'string', 'minLength': 1, 'maxLength': 200},
                                    'days_late': {'type': 'integer', 'minimum': 1, 'maximum': MAX_DAYS},
                                    'undelivered_units': {'type': 'integer', 'minimum': 0, 'maximum': 1000000}}}},
    {'name': 'calc_inventory',
     'description': _UNITS + _PROV + 'Inventory arithmetic. kind days_of_cover needs on_hand_units, daily_demand (units, units a day). '
                    'kind safety_stock needs z, sigma_daily, lead_days. kind reorder_point needs mean_daily_demand, lead_days and '
                    'optionally safety_stock_units. kind eoq needs annual_demand, order_cost_usd, holding_cost_usd_per_unit_year. '
                    'The state does not show service level, demand spread or ordering and holding cost: you supply them '
                    '(PROVISIONAL, needs practitioner value). Example: {"kind": "days_of_cover", "on_hand_units": 8, "daily_demand": 2}.',
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['kind'],
                     'properties': {'kind': {'type': 'string', 'enum': list(INVENTORY_KINDS)},
                                    **{n: dict(_NUM) for n in ('on_hand_units', 'daily_demand', 'z', 'sigma_daily', 'lead_days',
                                                               'mean_daily_demand', 'safety_stock_units', 'annual_demand',
                                                               'order_cost_usd', 'holding_cost_usd_per_unit_year')}}}},
    {'name': 'calc_moving_average',
     'description': _UNITS + 'The mean of the last `window` of your `values`, as a simple forecast of the next value. '
                    'Example: {"values": [3, 4, 5, 4], "window": 3}.',
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['values', 'window'],
                     'properties': {'values': {'type': 'array', 'minItems': 1, 'maxItems': MAX_LIST, 'items': {'type': 'number'}},
                                    'window': {'type': 'integer', 'minimum': 1, 'maximum': MAX_LIST}}}},
]
DOMAIN_TOOL_NAMES = tuple(t['name'] for t in DOMAIN_TOOLS)


def _clean(value):
    """Every number in a result must be finite (JSON has no Infinity or NaN) and -0.0 is shown as 0.0."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DomainError('the result is out of range')
        return value + 0.0
    return value


def run_calculator(name, arguments, view):
    """Run one calculator tool against a visible view. Returns the data, or raises DomainError (a refusal that changes nothing).
    Any arithmetic overflow becomes a DomainError, and a result with a non-finite number is refused."""
    try:
        return _clean(_run(name, arguments, view))
    except (OverflowError, ZeroDivisionError, ValueError, TypeError, KeyError, RecursionError) as exc:
        if isinstance(exc, DomainError):
            raise
        raise DomainError('the arguments cannot be used') from None


def _run(name, arguments, view):
    if not isinstance(arguments, dict):
        raise DomainError('arguments must be an object')
    allowed = {t['name']: set(t['inputSchema']['properties']) for t in DOMAIN_TOOLS}
    if name not in allowed:
        raise DomainError('unknown calculator')
    extra = set(arguments) - allowed[name]
    if extra:
        raise DomainError('unknown arguments')
    if name == 'calc_moving_average':
        return moving_average(arguments.get('values'), arguments.get('window'))
    if name == 'calc_inventory':
        return inventory(arguments)
    ds = domain_state(view)
    if name == 'calc_recovery_cost':
        return recovery_cost(ds, arguments.get('choice'), arguments.get('quantity'))
    return lateness_cost(ds, arguments.get('order_id'), arguments.get('days_late'), arguments.get('undelivered_units'))
