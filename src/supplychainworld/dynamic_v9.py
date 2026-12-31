"""Deterministic operational kernel for the S01 v0.9 scenario family (issue #91, items #84 and #85).

Built beside `dynamic_v7.py` (and v0.1 to v0.7), all untouched; v0.7 is reused by subclassing. The number 9 is chosen on
purpose: `world_mcp_v8` and `agent_runner_v8` are the harness tool contract v0.8 on top of the v0.7 kernel, so an S01
world called "v8" would be confused with them. Every business rule and every number is the v0.7 (= v0.6 = v0.4) rule
and number: all PROVISIONAL, needs practitioner value; not reviewed by a practitioner. What is new is exactly this:

1. WORKED EXAMPLES in the stated rules (#85): one per penalty type, one for the penalty cap and one for cancellation.
   Each is plain arithmetic on made-up illustration numbers that say they are not an order in this plant; none is
   derived from a hidden parameter, so twin scenarios still look identical before the firm notice.
2. `cancelled_by` on every order row (#84): `null` until units are cancelled, then `world_rule` (the cancel_after tier
   rule closed the order). The agent has no tool that cancels, so a cancellation is always the world's own rule and is
   never an agent action.
3. A DAYS ARGUMENT on `advance_day` (#84), built in `agent_runner_v9.py` (the runner), not here.

Schema and runtime version are `9.0`; the scenario id rule (opaque label of the visible parameters) is v0.5's, so the
labels equal the v0.7 labels.
"""
from copy import deepcopy

from .dynamic_v7 import (CONVENTION_PARAMETERS_V7, CONVENTION_STATEMENTS_V7, OperationalWorldV7,  # noqa: F401
                         ScenarioV7, lateness_line, opaque_label)

SCHEMA = '9.0'
SCORECARD_SCHEMA = 'dyn-scorecard-9'
CANCELLED_BY_WORLD = 'world_rule'

WORKED_EXAMPLES = {
    'example_percent_of_value': (
        'Worked example (made-up numbers, not an order in this plant), percent_of_value: 37 undelivered units, '
        'unit_value 25 and penalty_rate 150 cost 37 x 25 x 150 / 10000 = 13.875, which is 13 USD for that day after '
        'rounding down.'),
    'example_fixed_per_unit': (
        'Worked example (made-up numbers, not an order in this plant), fixed_per_unit: 40 units still undelivered at '
        'the close of the due_day with penalty_rate 3 cost 40 x 3 = 120 USD once, at that close, and nothing at any '
        'later close.'),
    'example_per_unit_per_day': (
        'Worked example (made-up numbers, not an order in this plant), per_unit_per_day: 40 units short with '
        'penalty_rate 2 cost 40 x 2 = 80 USD at every close from the due_day on; still 40 short at three closes costs '
        '240 USD.'),
    'example_penalty_cap': (
        'Worked example (made-up numbers, not an order in this plant), penalty_cap_pct: an order of 100 units at '
        'unit_value 25 is worth 2500 USD, so penalty_cap_pct 20 stops its penalties at 500 USD in total; a daily '
        'amount that would pass 500 USD is cut to what is left under it.'),
    'example_cancellation': (
        'Worked example (made-up numbers, not an order in this plant), cancel_after: with due_day 5 and '
        'cancel_days_after_due 2, the undelivered units are cancelled at the close of day 7, after that close\'s '
        'shipping and penalty, and the order row then shows cancelled_by world_rule.'),
    'cancelled_by': (
        'Every order row has cancelled_by: null while nothing was cancelled, and world_rule once the cancellation '
        'rule of its tier closed it. You have no tool that cancels an order.'),
}
CONVENTION_STATEMENTS_V9 = dict(CONVENTION_STATEMENTS_V7)
CONVENTION_STATEMENTS_V9.update(WORKED_EXAMPLES)
CONVENTION_PARAMETERS_V9 = deepcopy(CONVENTION_PARAMETERS_V7)
CONVENTION_PARAMETERS_V9['cancelled_by_values'] = [None, CANCELLED_BY_WORLD]


def conventions_block_v9():
    """A fresh copy of the block shown to the agent under `rules['conventions']` in v0.9."""
    return {'statements': dict(CONVENTION_STATEMENTS_V9), 'parameters': deepcopy(CONVENTION_PARAMETERS_V9)}


def with_cancelled_by(rows):
    """Order rows with `cancelled_by` added: world_rule when any units were cancelled, else null."""
    return [{**o, 'cancelled_by': CANCELLED_BY_WORLD if o['cancelled'] > 0 else None} for o in rows]


class ScenarioV9(ScenarioV7):
    """v0.7 scenario fields and validation (opaque label rule included); only the version differs."""

    def __init__(self, **kw):
        if kw.get('schema_version', SCHEMA) != SCHEMA or kw.get('runtime_version', SCHEMA) != SCHEMA:
            raise ValueError('unsupported scenario or runtime version')
        kw = {k: v for k, v in kw.items() if k not in ('schema_version', 'runtime_version')}
        super().__init__(**kw)
        self.schema_version = self.runtime_version = SCHEMA


class OperationalWorldV9(OperationalWorldV7):
    """v0.7 world, same rules and numbers, plus the worked examples and `cancelled_by` on every order row."""

    def __init__(self, horizon_days: int = 5, *, scenario: ScenarioV9):
        if not isinstance(scenario, ScenarioV9):
            raise TypeError('scenario must be a ScenarioV9')
        super().__init__(horizon_days, scenario=scenario)

    def snapshot(self):
        s = super().snapshot()
        s['schema_version'] = s['runtime_version'] = SCHEMA
        s['orders'] = with_cancelled_by(s['orders'])
        return s

    def observation(self):
        obs = super().observation()
        obs['rules']['conventions'] = conventions_block_v9()
        return obs

    def scorecard(self):
        card = super().scorecard()
        card['schema'] = SCORECARD_SCHEMA
        return card
