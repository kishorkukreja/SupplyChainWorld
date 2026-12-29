"""Tool contract v0.8 for S01: an optional `action_id` on every action tool (issue #108). Built beside v0.7, which is untouched.

What changes and what does not:
* The world kernel (`dynamic_v7.OperationalWorldV7`), the state schema, the fixtures and the independent checker
  (`dynamic_verifier_v7`) are the v0.7 ones. A call WITHOUT an id is handled by the inherited v0.7 runner and behaves exactly
  as in v0.7 (a property test compares whole episodes).
* New: `commit_recovery`, `release_production` and `advance_day` each take an optional `action_id`. The inherited runner
  already refuses a repeated id and applies nothing (category `repeated_commitment`); that stays as the backstop. The
  first-answer reply for a repeat is given by the MCP session (`world_mcp_v8`), which never lets a repeat reach the runner.
* The tool list the agent sees, and the stated rules, change (one rule restated, one added), so the transcript schema label
  changes and `replay_v8` accepts it. Replay itself is the v0.7 replay.

All numbers are PROVISIONAL, needs practitioner value. Scripted policies prove nothing about model ability.
"""
from .agent_runner_v7 import (MAX_ATTEMPTS_PER_DAY, MAX_TOTAL_ATTEMPTS, POLICIES_V7, RULES_V7, TOOL_RULES_V7,  # noqa: F401
                              TRANSCRIPT_SCHEMA_V7, ObservableRunnerV7, ViewTracker, _ReplayedAgentError, replay_v7,
                              scripted_policy_v7)
from .dynamic_v6 import AUTO_PREFIX

TRANSCRIPT_SCHEMA_V8 = 'dyn08-transcript-8'
POLICIES_V8 = POLICIES_V7
ID_TOOLS = ('commit_recovery', 'release_production', 'advance_day')

RULES_V8 = dict(RULES_V7)
RULES_V8['once_only'] = (
    'A recovery purchase cannot be undone and each purchase executes once: the same purchase (same day, choice and quantity) '
    'repeated on the same day without a distinct action id is refused. Send a distinct action_id for each lot you buy on '
    'purpose; ids starting with %s are reserved.' % AUTO_PREFIX)
RULES_V8['repeat_id'] = (
    'commit_recovery, release_production and advance_day each take an optional action_id, a distinct text you choose for '
    'that call. If a call may not have gone through, send it again with the same action_id: it is never applied twice and '
    'you get the first answer back. The same action_id on a different call is refused. A call without an action_id is a '
    'new call every time.')
TOOL_RULES_V8 = {k: tuple(v) for k, v in TOOL_RULES_V7.items()}
for _tool in ID_TOOLS:
    TOOL_RULES_V8[_tool] = tuple(TOOL_RULES_V8.get(_tool, ())) + ('repeat_id',)


class ObservableRunnerV8(ObservableRunnerV7):
    def tool_definitions(self):
        defs = super().tool_definitions()
        for spec in defs:
            if spec['name'] in ID_TOOLS:
                spec['optional_arguments'] = ['action_id']
                spec['rules'] = list(TOOL_RULES_V8.get(spec['name'], ()))
        return defs

    def transcript(self):
        out = super().transcript()
        out['schema'] = TRANSCRIPT_SCHEMA_V8
        return out


scripted_policy_v8 = scripted_policy_v7


def replay_v8(transcript, world_factory):
    """Re-run a recorded v0.8 interaction on a fresh world with the v0.8 runner (the tool list in each view differs from
    v0.7). Same steps and checks as `replay_v7`; the world is the v0.7 world. Returns (ok, differences)."""
    if transcript.get('schema') != TRANSCRIPT_SCHEMA_V8:
        raise ValueError('unsupported transcript schema')
    attempts, limits = transcript['attempts'], transcript['limits']
    runner = ObservableRunnerV8(world_factory(), granted=tuple(transcript['granted_authority']),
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
