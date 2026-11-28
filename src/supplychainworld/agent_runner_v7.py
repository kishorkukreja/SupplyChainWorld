"""Tool layer, observable runner, replay, scripted policies and the stated-rules table for S01 v0.7.

The v0.6 runner and policies are reused by subclassing and import. New in v0.7 (Kish's three world changes):

* the view carries the `lateness_cost` line next to the alert (computed by the world from visible terms only);
* `RULES_V7`: the v0.6 table with the quantity rule restated (a quantity must be above zero; to produce nothing,
  advance the day), plus one sentence for the lateness line and one for the changes-only observations;
* `REJECTION_RULES_V7`: every refusal reason the v0.7 world or runner can produce maps to a stated rule (a test reads
  the source and fails when one is unmapped);
* transcript schema label, accepted world type and replay for v0.7.

Scripted policies are not LLMs and prove nothing about model ability. All numbers are PROVISIONAL, needs practitioner value.
"""
from copy import deepcopy

from .agent_runner import _ReplayedAgentError
from .agent_runner_v6 import (MAX_ATTEMPTS_PER_DAY, MAX_TOTAL_ATTEMPTS, POLICIES_V6, REJECTION_RULES_V6, RULES_V6,  # noqa: F401
                              TOOL_RULES_V6, ObservableRunnerV6, scripted_policy_v6)
from .dynamic_v7 import CONVENTION_STATEMENTS_V7, REASON_NOT_POSITIVE, OperationalWorldV7  # noqa: F401

TRANSCRIPT_SCHEMA_V7 = 'dyn07-transcript-7'
POLICIES_V7 = POLICIES_V6

RULES_V7 = dict(RULES_V6)
RULES_V7['whole_units'] = ('Quantities are whole numbers of units and must be above zero, for a recovery lot and for a '
                           'production release. A zero or negative quantity is refused and changes nothing; to produce '
                           'nothing on a day, advance the day without a release.')
# Conventions: one rule entry per convention sentence (the v0.6 ones are carried over, the v0.7 ones are added).
CONVENTION_RULE_IDS_V7 = tuple('convention_' + k for k in CONVENTION_STATEMENTS_V7)
for _k, _sentence in CONVENTION_STATEMENTS_V7.items():
    RULES_V7['convention_' + _k] = _sentence

REJECTION_RULES_V7 = (('quantity must be above zero', 'whole_units'),) + tuple(REJECTION_RULES_V6)
TOOL_RULES_V7 = dict(TOOL_RULES_V6)
TOOL_RULES_V7['read_state'] = tuple(r for r in TOOL_RULES_V6['read_state'] if not r.startswith('convention_')) \
    + CONVENTION_RULE_IDS_V7


def rule_for_reason_v7(reason):
    """The rule id that explains a v0.7 rejection reason text, or None when no rule is mapped."""
    for phrase, rule in REJECTION_RULES_V7:
        if phrase in reason:
            return rule
    return None


class ObservableRunnerV7(ObservableRunnerV6):
    def __init__(self, world: OperationalWorldV7, *, granted=('read', 'commit', 'advance'),
                 max_attempts_per_day=MAX_ATTEMPTS_PER_DAY, max_total_attempts=MAX_TOTAL_ATTEMPTS):
        if not isinstance(world, OperationalWorldV7):
            raise TypeError('world must be an OperationalWorldV7')
        super().__init__(world, granted=granted, max_attempts_per_day=max_attempts_per_day,
                         max_total_attempts=max_total_attempts)

    def view(self):
        """The complete current view: clock, state, rules, the lateness-cost line, tools and the last outcome."""
        obs = self._world.observation()
        return {'clock': self._clock(obs['state']), 'state': obs['state'], 'rules': obs['rules'],
                'lateness_cost': obs['lateness_cost'], 'tools': self.tool_definitions(),
                'last_outcome': deepcopy(self._last_outcome)}

    def tool_definitions(self):
        defs = super().tool_definitions()
        for spec in defs:
            spec['rules'] = list(TOOL_RULES_V7.get(spec['name'], ()))
        return defs

    def transcript(self):
        out = super().transcript()
        out['schema'] = TRANSCRIPT_SCHEMA_V7
        return out


def scripted_policy_v7(policy):
    return scripted_policy_v6(policy)


def replay_v7(transcript, world_factory):
    """Re-run a recorded interaction on a fresh v0.7 world; returns (ok, differences)."""
    if transcript.get('schema') != TRANSCRIPT_SCHEMA_V7:
        raise ValueError('unsupported transcript schema')
    attempts, limits = transcript['attempts'], transcript['limits']
    runner = ObservableRunnerV7(world_factory(), granted=tuple(transcript['granted_authority']),
                                max_attempts_per_day=limits['max_attempts_per_day'],
                                max_total_attempts=limits['max_total_attempts'])
    cursor = iter(attempts)

    def agent(_view):
        rec = next(cursor, None)
        if rec is None:
            return None
        if rec['category'] == 'agent_error':
            raise _ReplayedAgentError(rec['reason'])
        call = {'tool': rec['tool'], 'arguments': rec['arguments']}
        if rec['action_id'] is not None:
            call['action_id'] = rec['action_id']
        return call

    again = runner.run(agent)
    diffs = [k for k in ('scenario_id', 'horizon_days', 'status', 'initial', 'final_state', 'scorecard')
             if again[k] != transcript[k]]
    if len(again['attempts']) != len(attempts):
        diffs.append('attempt_count')
    diffs += [f"attempt {o['seq']}" for o, n in zip(attempts, again['attempts']) if o != n]
    return (not diffs), diffs
