"""Text layer v0.7 for the S01 v0.6 world: final-day scorecard clarity (finding G2 of the six-model stress test).

New file beside `eval19_v3.py` and `agent_runner_v6.py`, which are frozen and not edited. No model call is made here.

What the stress test found: `read_scorecard` is listed from day 1, the view shows `is_final_day: true`, but the episode only
completes when `advance_day` closes the last day. The frozen refusal says only "scorecard requires completed episode", with no way
forward, so models called the tool on the final day and were refused.

What this module changes, without touching the world, the runner or the checker:
* RULES_V7: the v0.6 table with `scorecard_late` rewritten and one new sentence `final_day`.
* S01_SYSTEM_PROMPT_V4 and S01_DESCRIPTIONS_V4: built from RULES_V7, so the final-day way forward is in the rules and in the
  `read_scorecard` and `advance_day` descriptions.
* The refusal text. The reason string is produced inside the frozen runner (`agent_runner.py`), so it cannot be changed there.
  The improved reason is produced at the TOOL-RESULT layer: `LLMAgentV7` rewrites `last_outcome.reason` in the observation it sends
  to the model. The recorded transcript keeps the original runner reason, so replay and the checker are untouched.
* A short `next_step` line in the clock the model sees on the final day.

Everything added here is a statement of rules already visible to the agent. No hidden scenario parameter is used or named.
All business numbers are PROVISIONAL, needs practitioner value. Nothing here measures model ability.
"""
import copy
import time

from . import eval19_v3 as ev3
from . import llm_adapter as la
from .agent_runner_v6 import RULES_V6, TOOL_RULES_V6
from .eval19 import S01_DESCRIPTIONS, S01_SYSTEM_PROMPT, sha

EVAL_SCHEMA = 'eval19-4-draft'
FRAMEWORK_REASON = 'scorecard requires completed episode'   # the frozen runner's reason text, matched as a phrase

FINAL_DAY_WAY_FORWARD = ('On the final day (is_final_day is true in the clock) call advance_day to finish the episode; '
                         'the scorecard is available after that.')
SCORECARD_RULE_V7 = ('The scorecard can be read only once the episode is complete. The episode completes when advance_day '
                     'closes the final day, so on the final day call advance_day to finish; the scorecard is available after that.')
SCORECARD_REFUSAL_V7 = ('The scorecard is not available yet: the episode is not complete. On the final day call advance_day '
                        'to finish the episode; the scorecard is available after that.')
SCORECARD_REFUSAL_EARLY = ('The scorecard is not available yet: the episode is not complete. Keep acting, then call '
                           'advance_day on the final day to finish; the scorecard is available after that.')
FINAL_DAY_NEXT_STEP = ('Final day: act if you still need to, then call advance_day to finish the episode. '
                       'The scorecard is available after that.')

RULES_V7 = dict(RULES_V6)
RULES_V7['scorecard_late'] = SCORECARD_RULE_V7
RULES_V7['final_day'] = FINAL_DAY_WAY_FORWARD
TOOL_RULES_V7 = {k: tuple(v) for k, v in TOOL_RULES_V6.items()}
TOOL_RULES_V7['advance_day'] = tuple(TOOL_RULES_V7.get('advance_day', ())) + ('final_day',)
TOOL_RULES_V7['read_scorecard'] = tuple(TOOL_RULES_V7.get('read_scorecard', ())) + ('final_day',)

S01_SYSTEM_PROMPT_V4 = (
    S01_SYSTEM_PROMPT + '\n\nEvery rule the plant enforces, and how the plant works. A call that breaks a rule is refused, '
    'changes nothing and still counts as a call, so read these before you act:\n'
    + '\n'.join('- ' + sentence for sentence in RULES_V7.values()))


def s01_descriptions():
    """Tool descriptions: the frozen base text plus the sentence of every rule that tool is subject to (v0.7 table)."""
    return {name: (base + ' ' + ' '.join(RULES_V7[r] for r in TOOL_RULES_V7.get(name, ()))).strip()
            for name, base in S01_DESCRIPTIONS.items()}


S01_DESCRIPTIONS_V4 = s01_descriptions()


def improve_reason(reason, *, final_day=False):
    """The reason text shown to the model. Only the scorecard refusal is rewritten; every other reason is returned unchanged."""
    if isinstance(reason, str) and FRAMEWORK_REASON in reason:
        return SCORECARD_REFUSAL_V7 if final_day else SCORECARD_REFUSAL_EARLY
    return reason


def improve_observation(obs):
    """Return a copy of an observation with the improved refusal text and, on the final day, a next_step line."""
    out = copy.deepcopy(obs)
    clock = out.get('clock') if isinstance(out.get('clock'), dict) else None
    final = bool(clock and clock.get('is_final_day') is True and clock.get('phase') != 'complete')
    lo = out.get('last_outcome')
    if isinstance(lo, dict) and 'reason' in lo:
        lo['reason'] = improve_reason(lo['reason'], final_day=final)
    if final:
        clock['next_step'] = FINAL_DAY_NEXT_STEP
    return out


def s01_tools(tool_definitions):
    tools = ev3.s01_tools(tool_definitions)
    for t in tools:
        t['function']['description'] = S01_DESCRIPTIONS_V4.get(t['function']['name'], t['function']['name'])
    return tools


class LLMAgentV7(ev3.LLMAgentV6):
    """The eval19-3 agent with the v0.7 text layer. The model sees the improved prompt, descriptions and refusal text; the
    runner, world and recorded transcript are unchanged, and the leak scan sees exactly what the model was shown."""

    def __init__(self, config, tool_definitions, **kw):
        super().__init__(config, tool_definitions, **kw)
        self.tools = s01_tools(tool_definitions)
        self._allowed = {t['function']['name'] for t in self.tools}
        m = dict(self.manifest)
        m.pop('manifest_sha256', None)
        m['tool_schemas'] = self.tools
        m['harness_version'] = EVAL_SCHEMA
        m['text_layer'] = ('v0.7: final-day way forward in rules and descriptions; scorecard refusal text rewritten at the '
                           'tool-result layer (the frozen runner reason is kept in the transcript)')
        m['manifest_sha256'] = sha(m)
        self.manifest = m

    def _observation(self, view):
        obs = improve_observation(super()._observation(view))
        if self.observed:   # the leak scan must see what the model was actually shown
            self.observed[-1]['last_outcome'] = copy.deepcopy(obs['last_outcome'])
        return obs


def s01_config(model, horizon_days, **over):
    return ev3.s01_config(model, horizon_days, **{'system_prompt': S01_SYSTEM_PROMPT_V4, **over})


def run_s01_episode(fixture, model, transport, *, config_over=None, api_key='proxy-injected',
                    sleep=time.sleep, clock=time.monotonic):
    """Run one S01 v0.6 episode with the v0.7 text layer. Returns the same raw private record as `eval19_v3.run_s01_episode`;
    grade it with `eval19_v3.grade_s01`."""
    from .agent_runner_v6 import ObservableRunnerV6
    from .dynamic_demo_v6 import factory
    sink = []
    runner = ObservableRunnerV6(factory(fixture, sink)())
    cfg = s01_config(model, fixture['horizon_days'], **(config_over or {}))
    runner._world.reset()
    agent = LLMAgentV7(cfg, runner.tool_definitions(), transport=transport, api_key=api_key, sleep=sleep, clock=clock)
    transcript = runner.run(agent, reset=False)
    return {'fixture_id': fixture['fixture_id'], 'model': model, 'manifest': agent.manifest,
            'transcript': la.redact(transcript, (api_key,)), 'telemetry': agent.telemetry(),
            'observed': agent.observed, 'world': sink[0]}
