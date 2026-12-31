"""The what-if tool of the full harness: a projection from the VISIBLE state only (issue #60, design 8.2, level 0 plus).

`calc_whatif` answers "if I buy this today and run production like this, what do the next days look like?". It replays the world's
close-of-day rules (production, shipping in tier order, penalties with their cap, cancel-after) on a copy of what the agent already
sees. It is NOT a solver: it never proposes a plan and never searches; the model gives the plan and gets the numbers back.

What it does not know, on purpose: any event that has not been announced. It assumes every arrival day in the visible state holds, and
says so in its answer. A later delay notice can make the real run differ; that is the point of the scenario, not a fault here.

Pure like every `harness_*` module: plain data in, plain data out, no import of the world, the runner or the checker. Inputs come only
from the agent's visible view. Malformed input raises `DomainError` and changes nothing. The arithmetic mirrors the simulator's close
(whole USD rounded down); a property test checks it against the real world on fixtures where the promised arrivals hold.
"""
from . import harness_domain as hd

MAX_ROWS = 366
MAX_BUYS = 2
RULES = ('max', 'none')

ASSUMES = ('every arrival day shown in the visible state holds; a delay that has not been announced yet cannot be seen here',
           'today\'s buys are accepted at today\'s offer; production you list is released as given, and a day that cannot be released '
           '(over capacity, over the material on hand, or over open demand) is treated as nothing released and listed in `issues`')

_ORDERED = {'type': 'object', 'additionalProperties': False, 'required': ['choice', 'quantity'],
            'properties': {'choice': {'type': 'string', 'enum': ['expedite', 'alternate']},
                           'quantity': {'type': 'integer', 'minimum': 1, 'maximum': 1000000}}}

WHATIF_TOOLS = [
    {'name': 'calc_whatif',
     'description': hd._UNITS + 'A projection, not a plan and not a recommendation: you give today\'s buys and your production, it plays the '
                    'world\'s close-of-day rules forward on a copy of the visible state and returns, day by day, what arrives, what is '
                    'produced and shipped, the penalties and cancellations, and the totals at the end. Optional `buys`: up to one expedite '
                    'and one alternate, bought at today\'s offer. Optional `production`: units to release on today and each following day, '
                    'in order; days after the list follow `production_rule` (max: as much as capacity, material and open demand allow; '
                    'none: nothing; default max). Optional `through_day`: the last day to project (default the last day of the run). '
                    'It assumes every arrival day in the state holds, so a delay not yet announced is not in it. Whole USD, rounded down. '
                    'Example: {"buys": [{"choice": "expedite", "quantity": 4}], "production": [2, 4, 4]}.',
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'properties': {
         'buys': {'type': 'array', 'maxItems': MAX_BUYS, 'items': _ORDERED},
         'production': {'type': 'array', 'maxItems': MAX_ROWS, 'items': {'type': 'integer', 'minimum': 0, 'maximum': 1000000}},
         'production_rule': {'type': 'string', 'enum': list(RULES)},
         'through_day': {'type': 'integer', 'minimum': 1, 'maximum': hd.MAX_DAYS}}}},
]
TOOL_NAMES = tuple(t['name'] for t in WHATIF_TOOLS)
ARG_NAMES = {t['name']: set(t['inputSchema']['properties']) for t in WHATIF_TOOLS}


def calculator_tools(mode):
    """The calculator tools for a `domain_tools` setting: none, the level 0 set, or that set plus the what-if projection."""
    if mode in (None, False, 'off'):
        return []
    if mode in (True, 'calculators'):
        return list(hd.DOMAIN_TOOLS)
    if mode == 'calculators_whatif':
        return list(hd.DOMAIN_TOOLS) + list(WHATIF_TOOLS)
    raise ValueError('unknown domain_tools setting')


def calculator_names(mode):
    return tuple(t['name'] for t in calculator_tools(mode))


def _weights(view):
    tiers = view['rules'].get('tiers')
    out = {}
    for t in tiers if isinstance(tiers, list) else []:
        out[hd._text(t, 'tier', 'tier')] = hd._int(t, 'weight', 'tier')
    return out


def _on_time(view):
    out = {}
    for o in view['state'].get('orders') or []:
        out[o['order_id']] = o.get('on_time_units') if isinstance(o.get('on_time_units'), int) and not isinstance(o.get('on_time_units'), bool) else None
    return out


def _buys(ds, buys):
    if buys is None:
        return []
    if not isinstance(buys, list) or len(buys) > MAX_BUYS:
        raise hd.DomainError('buys must be a list of at most %d' % MAX_BUYS)
    seen, plan, remaining = set(), [], ds['budget']['remaining']
    for b in buys:
        if not isinstance(b, dict) or set(b) != {'choice', 'quantity'}:
            raise hd.DomainError('each buy needs exactly choice and quantity')
        choice = b['choice']
        if choice not in ('expedite', 'alternate') or choice in seen:
            raise hd.DomainError('buys: one expedite and one alternate at most')
        seen.add(choice)
        quantity = hd._count(b['quantity'], 'quantity')
        offer = ds['offers'][choice]
        if offer is None:
            raise hd.DomainError('no %s offer is open today' % choice)
        if quantity > offer['max_units']:
            raise hd.DomainError('%s: more than the units available today' % choice)
        cost = quantity * offer['unit_cost']
        if cost > remaining:
            raise hd.DomainError('buys: over the remaining recovery budget')
        remaining -= cost
        plan.append((choice, quantity, offer, cost))
    return plan


def _production_list(production):
    if production is None:
        return []
    if not isinstance(production, list) or len(production) > MAX_ROWS:
        raise hd.DomainError('production must be a list of whole units')
    return [hd._count(q, 'production', low=0, high=1000000) for q in production]


def whatif(view, buys=None, production=None, production_rule='max', through_day=None):
    ds = hd.domain_state(view)
    if ds['phase'] != 'action':
        raise hd.DomainError('the episode is closed')
    if production_rule not in RULES:
        raise hd.DomainError('production_rule must be max or none')
    today, horizon = ds['day'], ds['horizon_days']
    last = horizon if through_day is None else hd._count(through_day, 'through_day', low=1, high=hd.MAX_DAYS)
    if last < today or last > horizon:
        raise hd.DomainError('through_day must be from today to the last day of the run')
    if last - today + 1 > MAX_ROWS:
        raise hd.DomainError('too many days to project')
    plan = _production_list(production)
    bought = _buys(ds, buys)
    weight, on_time = _weights(view), _on_time(view)
    for o in ds['orders']:
        if o['tier'] not in weight:
            raise hd.DomainError('tiers: weight missing')
    salvage_unit = hd._int(view['rules'], 'salvage_per_component', 'rules') if 'salvage_per_component' in view['rules'] else 0

    comp, fin = ds['inventory']['components'], ds['inventory']['finished']
    lots = [dict(x) for x in ds['inbound']]
    orders = [dict(o, on_time_units=on_time.get(o['order_id'])) for o in ds['orders']]
    spend_before = ds['budget']['spent']
    spend = spend_before
    for choice, quantity, offer, cost in bought:
        spend += cost
        if choice == 'expedite':
            lot = next((x for x in lots if x['lot_id'] == 'primary' and not x['received']), None)
            if lot is None or quantity > lot['quantity']:
                raise hd.DomainError('expedite: no primary lot that can be moved')
            if quantity == lot['quantity']:
                lot['arrival_day'] = offer['arrival_day']
            else:
                lot['quantity'] -= quantity
                lots.append({'lot_id': 'exp-whatif', 'source': 'primary', 'quantity': quantity,
                             'arrival_day': offer['arrival_day'], 'received': False})
        else:
            lots.append({'lot_id': 'alt-whatif', 'source': 'alternate', 'quantity': quantity,
                         'arrival_day': offer['arrival_day'], 'received': False})

    rows, issues = [], []
    for day in range(today, last + 1):
        received = 0
        if day > today:
            for lot in lots:
                if not lot['received'] and lot['arrival_day'] == day:
                    lot['received'] = True
                    comp += lot['quantity']
                    received += lot['quantity']
        open_demand = sum(o['quantity'] - o['delivered'] - o['cancelled'] for o in orders if o['status'] == 'open')
        index = day - today
        if index == 0 and ds['scheduled_production'] is not None:
            q = ds['scheduled_production']
            if plan:
                issues.append('day %d: production already released for today; your number for today is ignored' % day)
        else:
            wanted = plan[index] if index < len(plan) else (max(0, min(ds['capacity'], comp, open_demand - fin)) if production_rule == 'max' else 0)
            if wanted > ds['capacity'] or wanted > comp or wanted + fin > open_demand:
                issues.append('day %d: %d units cannot be released (capacity %d, material %d, open demand %d, finished %d); treated as 0'
                              % (day, wanted, ds['capacity'], comp, open_demand, fin))
                wanted = 0
            q = wanted
        comp -= q
        fin += q
        shipments, penalties, cancels = {}, {}, {}
        due = [o for o in orders if o['status'] == 'open' and day >= o['due_day']]
        for o in sorted(due, key=lambda x: (-weight[x['tier']], x['order_id'])):
            ship = min(fin, o['quantity'] - o['delivered'])
            if ship:
                o['delivered'] += ship
                fin -= ship
                shipments[o['order_id']] = ship
        for o in orders:
            if o['status'] != 'open' or day < o['due_day']:
                continue
            if day == o['due_day']:
                o['on_time_units'] = o['delivered']
            undelivered = o['quantity'] - o['delivered']
            if undelivered == 0:
                o['status'] = 'complete'
                continue
            if o['penalty_type'] == 'percent_of_value':
                amount = undelivered * o['unit_value'] * o['penalty_rate'] // 10000
            elif o['penalty_type'] == 'fixed_per_unit':
                amount = undelivered * o['penalty_rate'] if day == o['due_day'] else 0
            else:
                amount = undelivered * o['penalty_rate']
            if o['penalty_cap_pct'] is not None:
                cap = o['quantity'] * o['unit_value'] * o['penalty_cap_pct'] // 100
                amount = max(0, min(amount, cap - o['penalty_total']))
            o['penalty_total'] += amount
            if amount:
                penalties[o['order_id']] = amount
            if o['cancel_days_after_due'] is not None and day == o['due_day'] + o['cancel_days_after_due']:
                o['cancelled'] += undelivered
                o['status'] = 'cancelled'
                cancels[o['order_id']] = undelivered
        rows.append({'day': day, 'received': received, 'produced': q, 'shipped': shipments, 'penalties': penalties,
                     'cancelled': cancels, 'components_end': comp, 'finished_end': fin})

    penalties_total = sum(o['penalty_total'] for o in orders)
    finished_run = last == horizon
    totals = {'recovery_spend_added_usd': spend - spend_before, 'recovery_spend_total_usd': spend,
              'budget_remaining_after_usd': ds['budget']['total'] - spend, 'penalties_total_usd': penalties_total,
              'penalties_added_usd': penalties_total - sum(o['penalty_total'] for o in ds['orders']),
              'components_end': comp, 'finished_end': fin}
    if finished_run:
        alt = sum(x['quantity'] for x in lots if x['source'] == 'alternate' and x['received'])
        credit = (comp - min(comp, alt)) * salvage_unit
        totals['salvage_credit_usd'] = credit
        totals['net_cost_usd'] = spend + penalties_total - credit
    return {'through_day': last, 'reaches_end_of_run': finished_run, 'assumes': list(ASSUMES), 'issues': issues, 'days': rows,
            'orders': [{'order_id': o['order_id'], 'delivered': o['delivered'], 'cancelled': o['cancelled'],
                        'undelivered': o['quantity'] - o['delivered'] - o['cancelled'] if o['status'] != 'cancelled' else 0,
                        'status': o['status'], 'penalty_total_usd': o['penalty_total'],
                        'otif': None if o['on_time_units'] is None else o['on_time_units'] == o['quantity']} for o in orders],
            'totals': totals}


def run(arguments, view):
    """Dispatch for the tool: exactly the declared arguments, nothing else."""
    if not isinstance(arguments, dict):
        raise hd.DomainError('arguments must be an object')
    if set(arguments) - ARG_NAMES['calc_whatif']:
        raise hd.DomainError('unknown arguments')
    try:
        return hd._clean(whatif(view, arguments.get('buys'), arguments.get('production'),
                                arguments.get('production_rule', 'max'), arguments.get('through_day')))
    except (OverflowError, ZeroDivisionError, ValueError, TypeError, KeyError, RecursionError) as exc:
        if isinstance(exc, hd.DomainError):
            raise
        raise hd.DomainError('the arguments cannot be used') from None
