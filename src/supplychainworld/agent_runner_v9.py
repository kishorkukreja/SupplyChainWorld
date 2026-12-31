"""Tool layer, observable runner, replay and stated-rules table for S01 v0.9 (issue #91, items #84 and #85).

Built beside `agent_runner_v8.py` (which is untouched and keeps the v0.8 tool contract: the optional `action_id`). New:

* `advance_day` takes an optional `days` (a whole number above zero, default 1). The runner closes days one at a time on
  the world's own `close_day`, and stops after a close that ends the episode or after which a new signal or notice is
  visible at the next opening, so a quiet stretch costs one call and a surprise is never skipped past. The result says
  `days_advanced`. Every close is an ordinary recorded world event, so history, replay and the checker see the same days
  as before; the independent checker works out the stop for itself.
* `RULES_V9`: the v0.8 table with one sentence for `days`, one rule entry for every new convention sentence (the
  worked examples and `cancelled_by`), and the refusal text for a bad `days` mapped to a stated rule.
* transcript schema label, accepted world type and replay for v0.9.

Scripted policies are not LLMs and prove nothing about model ability. All numbers are PROVISIONAL, needs practitioner value.
"""
from .agent_runner import _ReplayedAgentError
from .agent_runner_v7 import (MAX_ATTEMPTS_PER_DAY, MAX_TOTAL_ATTEMPTS, REJECTION_RULES_V7, ViewTracker,  # noqa: F401
                              scripted_policy_v7)
from .agent_runner_v8 import ID_TOOLS, POLICIES_V8, RULES_V8, TOOL_RULES_V8, ObservableRunnerV8
from .dynamic_v9 import CONVENTION_STATEMENTS_V9, OperationalWorldV9

TRANSCRIPT_SCHEMA_V9 = 'dyn09-transcript-9'
POLICIES_V9 = POLICIES_V8
REASON_BAD_DAYS = 'days must be a whole number above zero'

RULES_V9 = dict(RULES_V8)
RULES_V9['advance_days'] = (
    'advance_day takes an optional days, a whole number above zero (default 1): it closes up to that many days, one at '
    'a time, and stops early after a close that ends the episode or after which a new signal or notice is shown at the '
    'next opening. The reply says days_advanced. Quiet days can be passed in one call; nothing is skipped past.')
CONVENTION_RULE_IDS_V9 = tuple('convention_' + k for k in CONVENTION_STATEMENTS_V9)
for _k, _sentence in CONVENTION_STATEMENTS_V9.items():
    RULES_V9['convention_' + _k] = _sentence
REJECTION_RULES_V9 = ((REASON_BAD_DAYS, 'advance_days'),) + tuple(REJECTION_RULES_V7)
TOOL_RULES_V9 = {k: tuple(v) for k, v in TOOL_RULES_V8.items()}
TOOL_RULES_V9['read_state'] = tuple(r for r in TOOL_RULES_V8['read_state'] if not r.startswith('convention_')) \
    + CONVENTION_RULE_IDS_V9
TOOL_RULES_V9['advance_day'] = tuple(TOOL_RULES_V8['advance_day']) + ('advance_days',)


def rule_for_reason_v9(reason):
    """The rule id that explains a v0.9 rejection reason text, or None when no rule is mapped."""
    for phrase, rule in REJECTION_RULES_V9:
        if phrase in reason:
            return rule
    return None


def _valid_days(value):
    return type(value) is int and value >= 1


class ObservableRunnerV9(ObservableRunnerV8):
    def __init__(self, world: OperationalWorldV9, *, granted=('read', 'commit', 'advance'),
                 max_attempts_per_day=MAX_ATTEMPTS_PER_DAY, max_total_attempts=MAX_TOTAL_ATTEMPTS):
        if not isinstance(world, OperationalWorldV9):
            raise TypeError('world must be an OperationalWorldV9')
        super().__init__(world, granted=granted, max_attempts_per_day=max_attempts_per_day,
                         max_total_attempts=max_total_attempts)

    def _validate(self, call, state):
        args = call.get('arguments') if isinstance(call.get('arguments'), dict) else {}
        if call.get('tool') == 'advance_day' and 'days' in args:
            if not _valid_days(args['days']):
                return 'invalid_arguments', 'days must be a whole number above zero'
            plain = {**call, 'arguments': {k: v for k, v in args.items() if k != 'days'}}
            return super()._validate(plain, state)
        return super()._validate(call, state)

    def _execute(self, call, state):
        if call['tool'] != 'advance_day':
            return super()._execute(call, state)
        w = self._world
        if w.snapshot()['phase'] != 'action':
            return super()._execute(call, state)           # the world's own refusal: the episode is over
        requested = (call.get('arguments') or {}).get('days', 1)
        closed = 0
        while closed < requested and w.snapshot()['phase'] == 'action':
            before = w.snapshot()
            seen = (len(before['signals']), len(before['notices']))
            result = w.close_day()
            if isinstance(result, dict) and result.get('accepted') is False:
                return result
            closed += 1
            after = w.snapshot()
            if after['phase'] != 'action' or (len(after['signals']), len(after['notices'])) != seen:
                break
        return {'accepted': True, 'closed_day': state['day'], 'days_advanced': closed}

    def tool_definitions(self):
        defs = super().tool_definitions()
        for spec in defs:
            spec['rules'] = list(TOOL_RULES_V9.get(spec['name'], ()))
            if spec['name'] == 'advance_day':
                spec['optional_arguments'] = ['action_id', 'days']
        return defs

    def transcript(self):
        out = super().transcript()
        out['schema'] = TRANSCRIPT_SCHEMA_V9
        return out


scripted_policy_v9 = scripted_policy_v7


def replay_v9(transcript, world_factory):
    """Re-run a recorded v0.9 interaction on a fresh world with the v0.9 runner. Returns (ok, differences)."""
    if transcript.get('schema') != TRANSCRIPT_SCHEMA_V9:
        raise ValueError('unsupported transcript schema')
    attempts, limits = transcript['attempts'], transcript['limits']
    runner = ObservableRunnerV9(world_factory(), granted=tuple(transcript['granted_authority']),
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
