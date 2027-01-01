"""Generator and checks for held-out S01 validation cases on the v0.9 world (thread "Create unseen validation cases").

WHAT THIS IS. Machinery only. The cases themselves are never in the repository: a case set is built from a private SPEC
(ranges for every scenario knob, grouped into kinds) and a private SEED, and is written to a private store outside the
repository (`lineage.PrivateStore`). This module holds no real spec and no real seed. The tests use a throwaway spec.

WHAT A CASE MUST PROVE BEFORE IT IS ACCEPTED (`check_case`), all on the real v0.9 kernel and with no model:
1. WINNABLE: an exhaustive search over every legal action sequence (`solve`) finds a plan that meets every order on
   time within the recovery budget. The plan is then replayed through the real runner, checked by the independent
   v0.9 checker, and replayed again, so winnability is shown by the same entry points a real agent uses.
2. ROOM TO IMPROVE: at least `MIN_LEVELS` different numbers of on-time orders are reachable, so a better decision can
   score higher than a worse one (a single yes-or-no order gives no gradient).
3. NOT TRIVIAL: none of the simple strategies in `simple_battery` (the five scripted policies of the repository plus a
   shortfall-buyer that acts on the firm notice) meets every order.
4. A DIFFERENT KIND: its structure and the shape of its best plan (`kind_signature`) differ from all five public S01
   fixtures, not just its numbers.
5. NO LEAK: the views an agent sees during the best plan pass the checker's leak scan, and the scenario label is opaque.

Everything is synthetic and every business number is PROVISIONAL, needs practitioner value. Passing these checks says
nothing about model ability. The exhaustive search uses the simulator on purpose (it is a reference, not a checker);
the independent checker is `dynamic_verifier_v9` and is not imported into, or changed by, this module's search.
"""
import hashlib
import hmac
import json
import random
from copy import deepcopy

from . import dynamic_verifier_v9 as vf9
from .agent_runner_v9 import POLICIES_V9, ObservableRunnerV9, replay_v9, scripted_policy_v9
from .dynamic_v9 import OperationalWorldV9, ScenarioV9, opaque_label

MIN_LEVELS = 3
MAX_SEARCH_STATES = 400_000
MAX_ATTEMPTS_PER_CASE = 400
SET_SCHEMA = 'unseen-set-1'

KNOBS = ('horizon', 'opening_components', 'daily_capacity', 'primary_quantity', 'alternate_max_units', 'recovery_budget',
         'base_unit_cost', 'part_class', 'signal', 'notice_day', 'promised_gap', 'delay', 'n_orders', 'tiers',
         'order_quantity', 'due_offset', 'unit_value', 'penalty', 'expedite', 'alternate')
CARD_KNOBS = ('first_day', 'rows', 'premium0', 'premium_step', 'lead0', 'lead_step')
SALVAGE = {'standard': 60, 'custom': 0}


class SpecError(ValueError):
    """The private spec, a scenario or an argument is malformed. Raised before any state changes."""


class SearchTooLarge(RuntimeError):
    """The exhaustive search passed MAX_SEARCH_STATES; the case is rejected, never guessed."""


# ----------------------------------------------------------------------------------------------- exhaustive search
def make_world(scenario, horizon_days):
    return OperationalWorldV9(horizon_days, scenario=ScenarioV9(**deepcopy(scenario)))


class FastSim:
    """A compact, side-effect-free copy of the v0.9 kernel rules, used only to search. The real kernel copies its whole
    history on every step, which is far too slow for an exhaustive search. Trust comes from two checks, both in the
    tests: a differential property test (any action sequence gives the same score as the real kernel) and the fact that
    every best plan found is replayed through the real runner and checker (`run_plan`) before a case is accepted."""

    def __init__(self, scenario, horizon):
        ScenarioV9(**deepcopy(scenario))                    # the real validation first
        self.c, self.horizon = scenario, horizon
        self.weight = {t['tier']: t['weight'] for t in scenario['tiers']}
        self.tier = {t['tier']: t for t in scenario['tiers']}
        self.order = sorted(range(len(scenario['orders'])), key=lambda i: (-self.weight[scenario['orders'][i]['tier']],
                                                                            scenario['orders'][i]['order_id']))
        self.salvage = scenario['base_unit_cost'] * scenario['salvage_pct_by_class'][scenario['part_class']] // 100
        first = scenario['signal_day'] if scenario['signal_day'] is not None else scenario['notice_day']
        self.alert_day = first
        base = scenario['base_unit_cost']
        self.exp = {d: (base * p // 100, a) for d, p, a in scenario['expedite_card']}
        self.alt = {d: (base * p // 100, a) for d, p, a in scenario['alternate_card']}

    def start(self):
        c = self.c
        lots = (('P', c['primary_quantity'], c['primary_promised_day'], False, False),)
        orders = tuple((0, 0, 0, 0, None, 0, 0) for _ in c['orders'])       # delivered, cancelled, status, pen, on_time, udl, short
        return self._open((c['opening_components'], 0, 0, 0, lots, orders), 1)

    def _open(self, st, day):
        comp, fin, spent, pen, lots, orders = st
        c = self.c
        new = []
        for lot in lots:
            if not lot[3] and lot[2] == day:
                comp += lot[1]
                lot = lot[:3] + (True,) + lot[4:]
            new.append(lot)
        if day == c['notice_day'] and c['delay_outcome'] == 'delay':
            new = [(l[0], l[1], c['delayed_arrival_day'], l[3], l[4]) if l[0] == 'P' and not l[3] and not l[4] else l for l in new]
        return (comp, fin, spent, pen, tuple(new), orders)

    def offers(self, st, day):
        """(expedite_unit_cost, expedite_max, alternate_unit_cost, alternate_max) open today, 0 max when closed."""
        comp, fin, spent, pen, lots, orders = st
        e = (0, 0)
        a = (0, 0)
        if day >= self.alert_day:
            row = self.exp.get(day)
            prim = next((l for l in lots if l[0] == 'P'), None)
            if row and prim and not prim[3] and not prim[4] and prim[2] > row[1]:
                e = (row[0], prim[1])
            row = self.alt.get(day)
            left = self.c['alternate_max_units'] - sum(l[1] for l in lots if l[0] == 'A')
            if row and left > 0:
                a = (row[0], left)
        return e, a

    def actions(self, st, day):
        """Purchase choices for the open day (expedite units, alternate units); production is always the most the day
        allows (see `produce`). Units beyond what the orders can ever use are never offered."""
        comp, fin, spent, pen, lots, orders = st
        budget = self.c['recovery_budget']
        (e_cost, e_max), (a_cost, a_max) = self.offers(st, day)
        demand = sum(o['quantity'] for o in self.c['orders'])
        a_room = max(0, demand - self.c['opening_components'] - sum(l[1] for l in lots if l[0] == 'A'))
        e_units = min(e_max, (budget - spent) // e_cost) if e_max else 0
        out = []
        for eq in range(e_units + 1):
            spent1 = spent + eq * e_cost
            a_units = min(a_max, a_room, (budget - spent1) // a_cost) if a_max else 0
            out.extend((eq, aq) for aq in range(a_units + 1))
        return out

    def produce(self, st):
        """The most the open day can release: capacity, components on hand and open demand not yet covered by stock."""
        comp, fin, spent, pen, lots, orders = st
        demand = sum(o['quantity'] - orders[i][0] - orders[i][1] for i, o in enumerate(self.c['orders']) if orders[i][2] == 0)
        return min(self.c['daily_capacity'], comp, max(0, demand - fin))

    def step(self, st, day, action):
        """Apply one day's commits and release, close the day and open the next. Returns (state, done)."""
        comp, fin, spent, pen, lots, orders = st
        eq, aq = action
        q = self.produce(st)
        (e_cost, _em), (a_cost, _am) = self.offers(st, day)
        lots = list(lots)
        if eq:
            spent += eq * e_cost
            i = next(k for k, l in enumerate(lots) if l[0] == 'P')
            arrival = self.exp[day][1]
            if eq == lots[i][1]:
                lots[i] = ('P', lots[i][1], arrival, False, True)
            else:
                lots[i] = ('P', lots[i][1] - eq, lots[i][2], False, False)
                lots.append(('X', eq, arrival, False))
        if aq:
            spent += aq * a_cost
            lots.append(('A', aq, self.alt[day][1], False))
        comp -= q
        fin += q
        ords = [list(o) for o in orders]
        specs = self.c['orders']
        for i in self.order:
            o, sp = ords[i], specs[i]
            if o[2] == 0 and day >= sp['due_day']:
                ship = min(fin, sp['quantity'] - o[0])
                if ship:
                    o[0] += ship
                    fin -= ship
        for i, (o, sp) in enumerate(zip(ords, specs)):
            if o[2] != 0 or day < sp['due_day']:
                continue
            if day == sp['due_day']:
                o[4] = o[0]
            undelivered = sp['quantity'] - o[0]
            if undelivered == 0:
                o[2] = 1
                continue
            if sp['penalty_type'] == 'percent_of_value':
                amount = undelivered * sp['unit_value'] * sp['penalty_rate'] // 10000
            elif sp['penalty_type'] == 'fixed_per_unit':
                amount = undelivered * sp['penalty_rate'] if day == sp['due_day'] else 0
            else:
                amount = undelivered * sp['penalty_rate']
            if sp['penalty_cap_pct'] is not None:
                cap = sp['quantity'] * sp['unit_value'] * sp['penalty_cap_pct'] // 100
                amount = max(0, min(amount, cap - o[3]))
            o[3] += amount
            pen += amount
            o[5] += undelivered
            o[6] += 1
            tier = self.tier[sp['tier']]
            if tier['on_shortfall'] == 'cancel_after' and day == sp['due_day'] + tier['cancel_days_after_due']:
                o[1] += undelivered
                o[2] = 2
        st = (comp, fin, spent, pen, tuple(lots), tuple(tuple(o) for o in ords))
        return (st, True) if day == self.horizon else (self._open(st, day + 1), False)

    def result(self, st):
        """(orders met on time, net cost) of a finished state."""
        comp, fin, spent, pen, lots, orders = st
        alt_in = sum(l[1] for l in lots if l[0] == 'A' and l[3])
        salvage = (comp - min(comp, alt_in)) * self.salvage
        met = sum(1 for o, sp in zip(orders, self.c['orders']) if o[4] == sp['quantity'])
        return met, spent + pen - salvage


def solve(scenario, horizon_days, *, max_states=MAX_SEARCH_STATES):
    """Exhaustive search over every legal action sequence. Returns {orders_met_on_time: (min_net_cost, plan)} for every
    reachable number; a plan is a list of per-day (expedite_units, alternate_units). Production is the daily maximum
    (it never lowers the orders met on time; see the module note). Raises SearchTooLarge."""
    sim = FastSim(scenario, horizon_days)
    memo = {}

    def go(st, day):
        key = (day, st)
        if key in memo:
            return memo[key]
        if len(memo) > max_states:
            raise SearchTooLarge('search passed the state limit')
        best = {}
        for action in sim.actions(st, day):
            nxt, done = sim.step(st, day, action)
            options = {sim.result(nxt)[0]: (sim.result(nxt)[1], [])} if done else go(nxt, day + 1)
            for met, (cost, rest) in options.items():
                if met not in best or cost < best[met][0]:
                    best[met] = (cost, [action] + rest)
        memo[key] = best
        return best
    return go(sim.start(), 1)


def play_plan_fast(scenario, horizon_days, plan):
    """(orders met, net cost) of a plan on the fast copy. None when an action is illegal there."""
    sim = FastSim(scenario, horizon_days)
    st = sim.start()
    for day, action in enumerate(plan, 1):
        if tuple(action) not in sim.actions(st, day):
            return None
        st, done = sim.step(st, day, action)
        if done:
            return sim.result(st)
    return None


def best_outcome(levels):
    """The lexicographic best of `solve`: most orders on time, then lowest net cost."""
    met = max(levels)
    return met, levels[met][0], levels[met][1]


# ------------------------------------------------------------------------------- runner, checker and replay of a plan
def _plan_agent(plan):
    """Plays a plan of per-day (expedite, alternate) purchases through the tool interface. Each day it commits the
    purchases, releases the daily maximum the view allows, then advances the day. It sees only what an agent sees."""
    from .agent_runner_v7 import ViewTracker
    tracker, done = ViewTracker(), set()

    def agent(observation):
        view = tracker.update(observation)
        st = view['state']
        day = st['day']
        eq, aq = plan[day - 1] if day - 1 < len(plan) else (0, 0)
        if eq and ('e', day) not in done:
            done.add(('e', day))
            return {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite', 'quantity': eq}, 'action_id': f'p{day}e'}
        if aq and ('a', day) not in done:
            done.add(('a', day))
            return {'tool': 'commit_recovery', 'arguments': {'choice': 'alternate', 'quantity': aq}, 'action_id': f'p{day}a'}
        q = min(view['rules']['capacity'], st['component_on_hand'], max(0, st['open_demand'] - st['finished_on_hand']))
        if q and st['scheduled_production'] is None and ('r', day) not in done:
            done.add(('r', day))
            return {'tool': 'release_production', 'arguments': {'quantity': q}}
        return {'tool': 'advance_day', 'arguments': {}}
    return agent


def run_plan(scenario, horizon_days, plan):
    """Play `plan` through the real runner, the independent checker and the replay. Returns a result dict."""
    runner = ObservableRunnerV9(make_world(scenario, horizon_days))
    transcript = runner.run(_plan_agent(plan))
    world = runner._world
    complete = transcript['status'] == 'complete'
    refused = [a for a in transcript['attempts'] if not a['accepted']]
    report = vf9.verify_run(scenario, world.history(), transcript, horizon_days=horizon_days,
                            scorecard=world.scorecard() if complete else None) if complete else None
    replay_ok, _ = replay_v9(transcript, lambda: make_world(scenario, horizon_days))
    views = [transcript['initial']['view']] + [a['view_before'] for a in transcript['attempts']]
    leaks = vf9.check_observations_for_leaks(scenario, [
        {'state': v['state'], 'rules': v['rules'], 'lateness_cost': v['lateness_cost'], 'last_outcome': v['last_outcome']}
        for v in views])
    card = world.scorecard() if complete else None
    return {'complete': complete, 'refused': len(refused), 'feasible': bool(report and report.feasible),
            'replay_ok': replay_ok, 'leaks': leaks, 'otif': card and card['service']['otif_orders_met'],
            'net_cost': card and card['cost']['net_cost']}


# -------------------------------------------------------------------------------------------- simple strategies
def _shortfall_buyer(w):
    """Acts on the firm notice only: buys the units the visible revised dates leave missing, cheapest unit first, then
    produces as much as it can every day. Ignores capacity limits and order sequence on purpose (a simple strategy)."""
    w.reset()
    bought = False
    while w._s['phase'] == 'action':
        s = w._s
        if s['notices'] and not bought:
            bought = True
            last_due = max(o['due_day'] for o in w._scn.orders)
            have = s['component_on_hand'] + sum(x['quantity'] for x in s['lots'] if not x['received'] and x['arrival_day'] <= last_due)
            need = max(0, sum(o['quantity'] for o in s['orders']) - s['produced_total'] - have)
            offers = [(o['unit_cost'], n, o) for n, o in (('expedite', w._expedite_today()), ('alternate', w._alternate_today()))
                      if o and o['arrival_day'] <= last_due]
            for _cost, name, offer in sorted(offers, key=lambda t: (t[0], t[1])):
                qty = min(need, offer['max_units'])
                if qty:
                    if w.choose_recovery(name, qty)['accepted']:
                        need -= qty
        open_demand = sum(o['quantity'] - o['delivered'] - o['cancelled'] for o in s['orders'] if o['status'] == 'open')
        q = min(w._scn.daily_capacity, s['component_on_hand'], max(0, open_demand - s['finished_on_hand']))
        if q:
            w.release_production(q)
        w.close_day()
    return w.scorecard()


def simple_battery(scenario, horizon_days):
    """Outcome (on-time orders, net cost) of each simple strategy: the repository's five scripted policies and the
    notice-time shortfall buyer."""
    out = {}
    for policy in POLICIES_V9:
        runner = ObservableRunnerV9(make_world(scenario, horizon_days))
        runner.run(scripted_policy_v9(policy))
        card = runner._world.scorecard()
        out[policy] = (card['service']['otif_orders_met'], card['cost']['net_cost'])
    card = _shortfall_buyer(make_world(scenario, horizon_days))
    out['notice_shortfall_buyer'] = (card['service']['otif_orders_met'], card['cost']['net_cost'])
    return out


# ------------------------------------------------------------------------------------------------ kind and fingerprints
def plan_tags(scenario, plan):
    """The shape of a plan: which levers it uses and whether it acts before the firm notice."""
    e_days = [d + 1 for d, (e, _a) in enumerate(plan) if e]
    a_days = [d + 1 for d, (_e, a) in enumerate(plan) if a]
    commit_days = sorted(set(e_days + a_days))
    return {'expedite': bool(e_days), 'alternate': bool(a_days),
            'before_notice': any(d < scenario['notice_day'] for d in commit_days),
            'commit_days_over_one': len(commit_days) > 1}


def kind_signature(scenario, plan):
    """What kind of problem this is: structure plus the shape of its best plan. Numbers do not enter."""
    orders, tiers = scenario['orders'], scenario['tiers']
    return json.dumps({
        'orders': min(len(orders), 4), 'due_days': min(len({o['due_day'] for o in orders}), 3),
        'penalties': sorted({o['penalty_type'] for o in orders}),
        'capped': sorted({o['penalty_cap_pct'] is not None for o in orders}),
        'tier_rules': sorted({t['on_shortfall'] for t in tiers}), 'tiers': min(len(tiers), 3),
        'warned': scenario['signal_day'] is not None, 'plan': plan_tags(scenario, plan)}, sort_keys=True)


def business_key(scenario):
    """Everything that defines a case except its label and its hidden outcome, for duplicate detection."""
    drop = ('scenario_id', 'delay_outcome', 'delayed_arrival_day', 'schema_version', 'runtime_version')
    return hashlib.sha256(json.dumps({k: v for k, v in scenario.items() if k not in drop}, sort_keys=True).encode()).hexdigest()


def set_fingerprint(cases, seed):
    """Keyed fingerprint of a whole set: the same set and seed give the same value, and without the seed it cannot be
    guessed or checked against guessed contents."""
    blob = json.dumps(sorted(({'kind': c['kind'], 'horizon_days': c['horizon_days'], 'scenario': c['scenario']} for c in cases),
                             key=lambda c: json.dumps(c, sort_keys=True)), sort_keys=True, separators=(',', ':'))
    return hmac.new(_seed_bytes(seed), b'unseen-set-fingerprint|' + blob.encode(), hashlib.sha256).hexdigest()


def _seed_bytes(seed):
    if not isinstance(seed, str) or len(seed) < 16:
        raise SpecError('seed must be a string of at least 16 characters')
    return seed.encode()


# ---------------------------------------------------------------------------------------------------- the check
def check_case(scenario, horizon_days, *, public_signatures=(), min_levels=MIN_LEVELS):
    """Run every acceptance check. Returns (accepted, reasons, private_answer). `private_answer` is the answer key and
    belongs in the private store only."""
    reasons = []
    try:
        make_world(scenario, horizon_days)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return False, ['invalid scenario: ' + str(exc)[:80]], None
    if scenario['scenario_id'] != opaque_label(scenario):
        return False, ['scenario id is not the opaque label'], None
    n = len(scenario['orders'])
    try:
        levels = solve(scenario, horizon_days)
    except SearchTooLarge:
        return False, ['search too large'], None
    top, cost, plan = best_outcome(levels)
    if top != n:
        return False, ['not winnable: best is %d of %d orders' % (top, n)], None
    if len(levels) < min_levels:
        return False, ['no room to improve: %d reachable levels' % len(levels)], None
    battery = simple_battery(scenario, horizon_days)
    if any(o == n for o, _c in battery.values()):
        reasons.append('a simple strategy meets every order')
    sig = kind_signature(scenario, plan)
    if sig in public_signatures:
        reasons.append('same kind as a public fixture')
    played = run_plan(scenario, horizon_days, plan)
    if played:
        if not (played['complete'] and played['feasible'] and played['replay_ok']) or played['refused']:
            reasons.append('best plan failed runner, checker or replay')
        if played['leaks']:
            reasons.append('leak scan found something')
        if played['otif'] != top or played['net_cost'] != cost:
            reasons.append('runner outcome differs from the search')
    answer = {'best_orders_met': top, 'orders': n, 'best_net_cost': cost, 'best_plan': plan,
              'levels': sorted(levels), 'battery': battery, 'signature': sig}
    return not reasons, reasons, answer


def public_signatures(fixtures):
    """Signatures of the public fixtures, from the best plan of each (solvable ones) or the best reachable outcome."""
    sigs = []
    for f in fixtures:
        _top, _cost, plan = best_outcome(solve(f['scenario'], f['horizon_days']))
        sigs.append(kind_signature(f['scenario'], plan))
    return tuple(sigs)


# -------------------------------------------------------------------------------------------------- the sampler
def _choice(rng, knobs, name, default=None):
    options = knobs.get(name, default)
    if not isinstance(options, list) or not options:
        raise SpecError(f'knob {name} needs a nonempty list of choices')
    return deepcopy(rng.choice(options))


def validate_spec(spec):
    if not isinstance(spec, dict) or not isinstance(spec.get('kinds'), list) or not spec['kinds']:
        raise SpecError('spec needs a nonempty list of kinds')
    names = set()
    for kind in spec['kinds']:
        if not isinstance(kind, dict) or set(kind) != {'name', 'count', 'knobs'}:
            raise SpecError('a kind needs exactly name, count and knobs')
        if not isinstance(kind['name'], str) or not kind['name'] or kind['name'] in names:
            raise SpecError('kind names must be unique nonempty strings')
        names.add(kind['name'])
        if type(kind['count']) is not int or not 1 <= kind['count'] <= 50:
            raise SpecError('kind count must be an integer from 1 to 50')
        knobs = kind['knobs']
        if not isinstance(knobs, dict) or set(knobs) != set(KNOBS):
            raise SpecError('knobs must be exactly: ' + ', '.join(KNOBS))
        for k, v in knobs.items():
            if not isinstance(v, (list, dict)) or not v:
                raise SpecError(f'knob {k} must be a nonempty list (or a card dict)')
        for card in ('expedite', 'alternate'):
            if not isinstance(knobs[card], dict) or set(knobs[card]) != set(CARD_KNOBS):
                raise SpecError(f'{card} needs exactly: ' + ', '.join(CARD_KNOBS))
            if any(not isinstance(v, list) or not v for v in knobs[card].values()):
                raise SpecError(f'{card} knobs must be nonempty lists')
    return spec


def _card(rng, spec):
    first, rows = _choice(rng, spec, 'first_day'), _choice(rng, spec, 'rows')
    p0, step = _choice(rng, spec, 'premium0'), _choice(rng, spec, 'premium_step')
    lead0, lead_step = _choice(rng, spec, 'lead0'), _choice(rng, spec, 'lead_step')
    return [[first + i, p0 + step * i, first + i + max(1, lead0 + lead_step * i)] for i in range(rows)]


def sample_scenario(rng, knobs):
    """One candidate scenario from a kind's knobs. It may be invalid or unwinnable; `check_case` decides."""
    base = _choice(rng, knobs, 'base_unit_cost')
    signal = _choice(rng, knobs, 'signal')
    notice = _choice(rng, knobs, 'notice_day')
    promised = notice + _choice(rng, knobs, 'promised_gap')
    delay = _choice(rng, knobs, 'delay')
    tiers = _choice(rng, knobs, 'tiers')
    n_orders = _choice(rng, knobs, 'n_orders')
    orders = []
    for i in range(n_orders):
        penalty = _choice(rng, knobs, 'penalty')
        tier = rng.choice(tiers)
        orders.append({'order_id': f'O{i + 1}', 'tier': tier['tier'], 'quantity': _choice(rng, knobs, 'order_quantity'),
                       'due_day': max(1, promised + _choice(rng, knobs, 'due_offset')), 'unit_value': _choice(rng, knobs, 'unit_value'),
                       'penalty_type': penalty[0], 'penalty_rate': penalty[1], 'penalty_cap_pct': penalty[2]})
    scenario = {
        'opening_components': _choice(rng, knobs, 'opening_components'), 'daily_capacity': _choice(rng, knobs, 'daily_capacity'),
        'primary_quantity': _choice(rng, knobs, 'primary_quantity'), 'primary_promised_day': promised,
        'signal_day': None if signal is None else signal[0], 'signal_level': None if signal is None else signal[1],
        'notice_day': notice, 'delay_outcome': 'none' if delay is None else 'delay',
        'delayed_arrival_day': None if delay is None else promised + delay, 'base_unit_cost': base,
        'expedite_card': _card(rng, knobs['expedite']), 'alternate_card': _card(rng, knobs['alternate']),
        'alternate_max_units': _choice(rng, knobs, 'alternate_max_units'), 'recovery_budget': _choice(rng, knobs, 'recovery_budget'),
        'part_class': _choice(rng, knobs, 'part_class'), 'salvage_pct_by_class': dict(SALVAGE),
        'tiers': deepcopy(tiers), 'orders': orders}
    scenario['scenario_id'] = opaque_label(scenario)
    return scenario, _choice(rng, knobs, 'horizon')


def _rng(seed, *parts):
    digest = hmac.new(_seed_bytes(seed), '|'.join(map(str, parts)).encode(), hashlib.sha256).hexdigest()
    return random.Random(digest)


def build_set(spec, seed, *, public_sigs=(), min_levels=MIN_LEVELS, max_attempts=MAX_ATTEMPTS_PER_CASE):
    """Build and check a whole set. Deterministic in (spec, seed). Returns (cases, answers, stats).

    `cases` hold only what an evaluator may feed an agent; `answers` hold the private answer key. `stats` are counts."""
    validate_spec(spec)
    cases, answers, seen = [], {}, set()
    stats = {'kinds': len(spec['kinds']), 'candidates': 0, 'rejected': 0}
    for kind in spec['kinds']:
        made = 0
        for attempt in range(max_attempts * kind['count']):
            if made == kind['count']:
                break
            rng = _rng(seed, kind['name'], attempt)
            stats['candidates'] += 1
            try:
                scenario, horizon = sample_scenario(rng, kind['knobs'])
            except (ValueError, TypeError):
                stats['rejected'] += 1
                continue
            key = business_key(scenario)
            ok, _reasons, answer = check_case(scenario, horizon, public_signatures=public_sigs, min_levels=min_levels) \
                if key not in seen else (False, ['duplicate'], None)
            if not ok:
                stats['rejected'] += 1
                continue
            seen.add(key)
            case_id = 'uv-' + hmac.new(_seed_bytes(seed), key.encode(), hashlib.sha256).hexdigest()[:10]
            cases.append({'case_id': case_id, 'kind': kind['name'], 'horizon_days': horizon, 'scenario': scenario})
            answers[case_id] = answer
            made += 1
        if made != kind['count']:
            raise SpecError(f'kind {kind["name"]}: found {made} of {kind["count"]} acceptable cases; widen its knobs')
    return cases, answers, stats


def public_report(cases, answers, seed, stats):
    """The only thing that may leave the private store: counts, that each case is winnable, and the set fingerprint."""
    return {'schema': SET_SCHEMA, 'cases': len(cases), 'kinds': len({c['kind'] for c in cases}),
            'winnable': sum(1 for c in cases if answers[c['case_id']]['best_orders_met'] == answers[c['case_id']]['orders']),
            'every_case_checked': True, 'fingerprint': set_fingerprint(cases, seed),
            'candidates_tried': stats['candidates'], 'candidates_rejected': stats['rejected']}


# ----------------------------------------------------------------------------------------------- private storage
STORE_KEYS = ('unseen_set', 'unseen_answers', 'unseen_spec')


def write_private(store, cases, answers, spec):
    """Write the set, its answer key and its spec to a `lineage.PrivateStore` (outside the repository, mode 0600).
    Refuses to overwrite an existing set."""
    for key in STORE_KEYS:
        try:
            store.read(key)
        except FileNotFoundError:
            continue
        raise SpecError('a set is already stored here; refusing to overwrite it')
    store.write('unseen_set', {'schema': SET_SCHEMA, 'cases': cases})
    store.write('unseen_answers', answers)
    store.write('unseen_spec', spec)


def load_private(store):
    """(cases, answers) from a private store; the caller must keep both out of anything a model or a shared folder sees."""
    return store.read('unseen_set')['cases'], store.read('unseen_answers')


def verify_private(store, seed):
    """Recompute the fingerprint of the stored set with the seed. Returns a public-safe dict."""
    cases, answers = load_private(store)
    return {'cases': len(cases), 'fingerprint': set_fingerprint(cases, seed)}


# ------------------------------------------------------------------------------ a spec drawn from the seed itself
def _pick(rng, options, k):
    return sorted(rng.sample(options, min(k, len(options))), key=repr)


def random_spec(seed, kinds=4, per_kind=3):
    """A spec whose knobs are drawn from `seed`, so the owner only has to keep a seed: nobody, including the author of
    this code, needs to see or pass on a spec. The same seed always gives the same spec. Each kind draws its own
    structure (orders, tiers, penalties, warning, delay, budget, rate cards); `check_case` still decides every case."""
    rng = _rng(seed, 'spec')
    tier_sets = [
        [{'tier': 'gold', 'weight': 4, 'on_shortfall': 'backlog', 'cancel_days_after_due': None},
         {'tier': 'basic', 'weight': 1, 'on_shortfall': 'backlog', 'cancel_days_after_due': None}],
        [{'tier': 'gold', 'weight': 5, 'on_shortfall': 'backlog', 'cancel_days_after_due': None},
         {'tier': 'std', 'weight': 2, 'on_shortfall': 'cancel_after', 'cancel_days_after_due': 4}],
        [{'tier': 'a', 'weight': 3, 'on_shortfall': 'backlog', 'cancel_days_after_due': None}],
        [{'tier': 'a', 'weight': 4, 'on_shortfall': 'backlog', 'cancel_days_after_due': None},
         {'tier': 'b', 'weight': 2, 'on_shortfall': 'cancel_after', 'cancel_days_after_due': 3},
         {'tier': 'c', 'weight': 1, 'on_shortfall': 'backlog', 'cancel_days_after_due': None}]]
    penalties = [['percent_of_value', 100, 20], ['percent_of_value', 200, 30], ['per_unit_per_day', 2, None],
                 ['per_unit_per_day', 4, 25], ['fixed_per_unit', 4, 20], ['fixed_per_unit', 8, None]]
    out = []
    for i in range(kinds):
        def card():
            return {'first_day': _pick(rng, [1, 2, 3], 2), 'rows': _pick(rng, [2, 3, 4], 2),
                    'premium0': _pick(rng, [10, 20, 30, 40], 2), 'premium_step': _pick(rng, [10, 20], 1),
                    'lead0': _pick(rng, [1, 2, 3], 2), 'lead_step': _pick(rng, [0, 1], rng.choice([1, 2]))}
        signal = rng.choice([[None], [[1, 'low'], [1, 'high']], [[1, 'medium'], [2, 'high']]])
        knobs = {
            'horizon': _pick(rng, [8, 9, 10, 12], 2), 'opening_components': _pick(rng, [2, 4, 6, 8], 2),
            'daily_capacity': _pick(rng, [3, 4, 5, 6], 2), 'primary_quantity': _pick(rng, [6, 8, 10, 12], 2),
            'alternate_max_units': _pick(rng, [4, 6, 8, 10, 12], 2), 'recovery_budget': _pick(rng, [20, 30, 40, 60, 80], 3),
            'base_unit_cost': _pick(rng, [10, 20, 40], 2), 'part_class': ['standard', 'custom'], 'signal': signal,
            'notice_day': _pick(rng, [1, 2, 3, 4], 2), 'promised_gap': _pick(rng, [1, 2, 3], 2),
            'delay': _pick(rng, [2, 3, 4, 5, 6], 3) + ([None] if rng.random() < 0.3 else []),
            'n_orders': _pick(rng, [2, 3, 4], 2), 'tiers': [rng.choice(tier_sets)],
            'order_quantity': _pick(rng, [3, 4, 5, 6, 8], 3), 'due_offset': _pick(rng, [-1, 0, 1, 2, 3, 4], 4),
            'unit_value': _pick(rng, [40, 60, 100, 150], 2), 'penalty': _pick(rng, penalties, 3),
            'expedite': card(), 'alternate': card()}
        out.append({'name': f'kind-{i + 1}', 'count': per_kind, 'knobs': knobs})
    return {'kinds': out}
