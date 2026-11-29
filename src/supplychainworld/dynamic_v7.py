"""Deterministic operational kernel for the S01 v0.7 scenario family (Kish's three world changes).

Built beside `dynamic_v6.py` (and v0.1 to v0.6), all untouched; v0.6 is reused by subclassing. Every business rule and
every number is the v0.6 (= v0.5 = v0.4) rule and number: all PROVISIONAL, needs practitioner value; not reviewed by a
practitioner. What is new in v0.7 is exactly three things and nothing else:

1. LATENESS-COST LINE (this module). While an alert is visible, the observation carries a `lateness_cost` line next
   to the alert: for each OPEN order, what one more day of undelivered units costs under that order's own penalty terms,
   and the order's cap, both in whole USD. It is computed only from the contract terms and the undelivered units that
   are already visible to the agent (`rules['orders']` and `state['orders']`), by `lateness_line`. It never says
   whether anything will be late or for how long, and nothing in it depends on the hidden scenario parameters, so
   twin scenarios that differ only in the hidden outcome still show identical observations until the firm notice.

2. NON-POSITIVE QUANTITIES ARE REFUSED BY THE WORLD (this module). A release or a recovery purchase whose quantity is
   a whole number at or below zero is refused with the reason `quantity must be above zero`, recorded as a rejected
   event (so it is replayable and checkable), and changes no state. To produce nothing on a day, advance the day
   without a release. In v0.6 a release of 0 was accepted and only added a day with nothing produced, so no valid
   outcome changes.

3. CHANGES-ONLY OBSERVATIONS (the runner, `agent_runner_v7.py`). The world itself is unchanged by this; the runner
   shows the first observation of an episode in full and every later one as the changes since the previous one.

Schema and runtime version are `7.0`; the scenario id rule (opaque label of the visible parameters) is v0.5's, so the
labels equal the v0.6 labels.
"""
from copy import deepcopy

from .dynamic_v3 import SIGNAL_TEXT, _tier  # noqa: F401
from .dynamic_v5 import LABEL_PATTERN, opaque_label  # noqa: F401
from .dynamic_v6 import (AUTO_PREFIX, CONVENTION_PARAMETERS, CONVENTION_STATEMENTS, OperationalWorldV6,  # noqa: F401
                         ScenarioV6, derived_commit_key)

SCHEMA = '7.0'
VALUES_STATUS = 'PROVISIONAL, needs practitioner value; not reviewed by a practitioner'
SCORECARD_SCHEMA = 'dyn-scorecard-7'
REASON_NOT_POSITIVE = 'quantity must be above zero'
REASON_NOT_WHOLE = 'quantity must be a positive integer'

LATENESS_BASIS = ('For each open order: the USD it would be charged for one more day of its undelivered units, worked '
                  'out from its own penalty terms and the undelivered units shown, and the most all penalties on that '
                  'order can add up to (penalty_cap_usd, null means no cap). This is arithmetic on the terms you can see. It '
                  'says nothing about whether or for how long anything will be late.')
CHARGED = {'percent_of_value': 'each day short, from the due day on',
           'per_unit_per_day': 'each day short, from the due day on',
           'fixed_per_unit': 'once, at the close of the due day'}

CONVENTION_STATEMENTS_V7 = dict(CONVENTION_STATEMENTS)
CONVENTION_STATEMENTS_V7['lateness_line'] = (
    'Once an alert is visible the observation shows a lateness_cost line: for each open order, penalty_per_day_late_usd '
    'is what one more day of its undelivered units costs under its own penalty terms (whole USD, rounded down), '
    'charged says when that amount is charged, and penalty_cap_usd is the most all penalties on the order can add up to '
    '(null means no cap). It is arithmetic on terms you can already see; it does not say whether or for how long '
    'anything will be late.')
CONVENTION_STATEMENTS_V7['quantities_above_zero'] = (
    'A quantity must be a whole number above zero. A release of zero or a negative number is refused and changes '
    'nothing; to produce nothing on a day, advance the day without a release.')
CONVENTION_STATEMENTS_V7['changes_only_observations'] = (
    'The first observation of the episode is complete. Every later observation lists only what changed since the '
    'previous one (under changes), plus the clock, the last outcome and, when it changed, the new lateness_cost line. '
    'read_state returns the complete current view at any time.')
CONVENTION_PARAMETERS_V7 = deepcopy(CONVENTION_PARAMETERS)
CONVENTION_PARAMETERS_V7.update({
    'lateness_per_day_rule': 'undelivered_units_times_penalty_terms_rounded_down_whole_usd',
    'lateness_cap_basis': 'percent_of_order_value_whole_usd',
    'minimum_quantity': 1,
    'observation_mode': 'first_full_then_changes_only'})


def conventions_block_v7():
    """A fresh copy of the block shown to the agent under `rules['conventions']` in v0.7."""
    return {'statements': dict(CONVENTION_STATEMENTS_V7), 'parameters': deepcopy(CONVENTION_PARAMETERS_V7)}


def lateness_line(rules_orders, state_orders):
    """The lateness-cost line for the open orders, from VISIBLE data only.

    `rules_orders` are the contract terms shown to the agent (`rules['orders']`), `state_orders` the order rows shown in
    the state. Nothing else is read, so the line cannot depend on a hidden parameter. Whole USD, rounded down."""
    terms = {o['order_id']: o for o in rules_orders}
    rows = []
    for o in state_orders:
        if o['status'] != 'open':
            continue
        t = terms[o['order_id']]
        undelivered = o['quantity'] - o['delivered'] - o['cancelled']
        if t['penalty_type'] == 'percent_of_value':
            per_day = undelivered * t['unit_value'] * t['penalty_rate'] // 10000
        else:
            per_day = undelivered * t['penalty_rate']
        cap = None if t['penalty_cap_pct'] is None else o['quantity'] * t['unit_value'] * t['penalty_cap_pct'] // 100
        rows.append({'order_id': o['order_id'], 'undelivered_units': undelivered, 'penalty_per_day_late_usd': per_day,
                     'charged': CHARGED[t['penalty_type']], 'penalty_cap_usd': cap})
    return {'basis': LATENESS_BASIS, 'orders': rows}


class ScenarioV7(ScenarioV6):
    """v0.6 scenario fields and validation (opaque label rule included); only the version differs."""

    def __init__(self, **kw):
        if kw.get('schema_version', SCHEMA) != SCHEMA or kw.get('runtime_version', SCHEMA) != SCHEMA:
            raise ValueError('unsupported scenario or runtime version')
        kw = {k: v for k, v in kw.items() if k not in ('schema_version', 'runtime_version')}
        super().__init__(**kw)
        self.schema_version = self.runtime_version = SCHEMA


class OperationalWorldV7(OperationalWorldV6):
    """v0.6 world, same rules and numbers, plus the lateness-cost line and the refusal of non-positive quantities."""

    def __init__(self, horizon_days: int = 5, *, scenario: ScenarioV7):
        if not isinstance(scenario, ScenarioV7):
            raise TypeError('scenario must be a ScenarioV7')
        super().__init__(horizon_days, scenario=scenario)

    def snapshot(self):
        s = super().snapshot()
        s['schema_version'] = s['runtime_version'] = SCHEMA
        return s

    def observation(self):
        obs = super().observation()
        obs['rules']['conventions'] = conventions_block_v7()
        obs['lateness_cost'] = lateness_line(obs['rules']['orders'], obs['state']['orders']) if self._alert_visible() else None
        return obs

    def choose_recovery(self, choice, quantity=None, commit_id=None):
        s = self._s
        if (s['phase'] == 'action' and self._alert_visible() and choice in ('expedite', 'alternate')
                and type(quantity) is int and quantity < 1):
            return self._reject('recovery', {'choice': choice, 'quantity': quantity, 'commit_id': commit_id},
                                REASON_NOT_POSITIVE)
        return super().choose_recovery(choice, quantity, commit_id)

    def release_production(self, quantity):
        s = self._s
        if s['phase'] == 'action' and s['scheduled_production'] is None:
            if type(quantity) is not int:
                return self._reject('release', {'quantity': quantity}, REASON_NOT_WHOLE)
            if quantity < 1:
                return self._reject('release', {'quantity': quantity}, REASON_NOT_POSITIVE)
        return super().release_production(quantity)

    def scorecard(self):
        card = super().scorecard()
        card['schema'] = SCORECARD_SCHEMA
        return card
