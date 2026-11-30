"""Model-facing side of the eval19-5 rerun on the S01 v0.7 world. Version `eval19-5`.

NO MODEL IS CALLED HERE. This module makes no network call by itself. It is a new file beside `eval19_v3.py`, `eval19_v4.py` and
`llm_adapter_v2.py`, none of which is edited. It joins pieces that already exist:

* WORLD: S01 v0.7 (`dynamic_v7`, `agent_runner_v7`): the lateness-cost line, a quantity of zero or less is refused, and the agent is
  shown the first view in full and after that only what changed.
* PROMPT AND TOOLS: built from the v0.7 rules table (`agent_runner_v7.RULES_V7`) with the final-day text of `eval19_v4`, and a base
  paragraph that says how the changes-only observations work. Tool descriptions and schemas come from the same table.
* AGENT: the length-aware agent of `llm_adapter_v2` (a cut reply gets its own nudge, a raised `max_tokens`, stop reason `truncated`).
  It reads the v0.7 observations, keeps the complete view itself (`ViewTracker`) and keeps the model's conversation coherent when the
  rolling window drops old exchanges (see `AgentV5._base_message`).
* GRADING: the independent checker `dynamic_verifier_v7.verify_run` on the recorded history and on every observation the agent was
  shown, `replay_v7` on a fresh world, and a leak scan over everything the model saw. A pass flag from the simulator is never used.

Spend rules are unchanged and enforced elsewhere: OpenRouter ids must be ':free' (`llm_adapter.AdapterConfig`, re-checked by
`llm_adapter_v2.check_route_allowed`); Sarvam goes through `sarvam_adapter.SarvamTransport`, which reserves each call's worst case
from the request's own `max_tokens`, so a raised cap is reserved at the raised price before the request leaves.

All business numbers are PROVISIONAL, needs practitioner value. Nothing here measures model ability.
"""
import copy
import json
import time

from . import eval19 as ev
from . import eval19_v3 as ev3
from . import eval19_v4 as ev4
from . import llm_adapter as la
from . import llm_adapter_v2 as lv2
from . import sarvam_adapter as sa
from .agent_runner_v5 import TOOL_RULES  # noqa: F401 - the v0.5 tool-rule table, extended below
from .agent_runner_v7 import RULES_V7 as WORLD_RULES_V7
from .agent_runner_v7 import TOOL_RULES_V7, ObservableRunnerV7, ViewTracker, replay_v7
from .dynamic_demo_v4 import METRICS, _get
from .dynamic_demo_v7 import actions_of, factory, load_fixtures  # noqa: F401
from .dynamic_verifier_v7 import check_observations_for_leaks, verify_run

EVAL_SCHEMA = 'eval19-5'
S01_ORDER_V7 = ('s07-sudden-5d', 's07-warned-delayed-10d', 's07-warned-no-delay-10d', 's07-multitier-cancel-10d',
                's07-alt-cheaper-10d')
READ_RESULT_KEY = 'read_state_result'
UNPARSED_KEY = 'unparsed_arguments'
UNPARSED_REFUSAL = ('Your tool call was not carried out: its arguments were not a valid JSON object. Nothing changed. '
                    'Send the arguments as one JSON object, for example {"quantity": 2}.')
HIDDEN_KEYS = ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'opening_components', 'hand_ledger',
               'oracle', 'known_wrong', 'optimal_cost', 'valid_alternatives', 'expected_outcome', 'baseline_score')

# --------------------------------------------------------------------------- prompt, rules and tools

OBSERVATION_RULE_WINDOW = (
    'The conversation keeps only your most recent exchanges. When older ones are dropped, the first message is replaced by a fresh '
    'complete view marked mode "full" with the step it describes, and the changes that follow apply to that view.')

RULES_V5 = dict(WORLD_RULES_V7)
RULES_V5['scorecard_late'] = ev4.SCORECARD_RULE_V7
RULES_V5['final_day'] = ev4.FINAL_DAY_WAY_FORWARD
RULES_V5['observation_window'] = OBSERVATION_RULE_WINDOW

TOOL_RULES_V5 = {k: tuple(v) for k, v in TOOL_RULES_V7.items()}
TOOL_RULES_V5['advance_day'] = tuple(TOOL_RULES_V5.get('advance_day', ())) + ('final_day',)
TOOL_RULES_V5['read_scorecard'] = tuple(TOOL_RULES_V5.get('read_scorecard', ())) + ('final_day',)
TOOL_RULES_V5['read_state'] = tuple(TOOL_RULES_V5.get('read_state', ())) + ('observation_window',)

S01_BASE_PROMPT_V5 = (
    "You run a small plant's supply recovery and production for a fixed number of simulated days, using tools. "
    'HOW YOU ARE SHOWN THE PLANT. Your first message is the COMPLETE view (mode "full", step 0): the clock, the state, the rules '
    '(including any recovery offers with their rate cards and the remaining recovery budget), the lateness_cost line, the tools and '
    'the outcome of your last call. After each tool call you get a short message (mode "delta") with the step number, the clock, the '
    'outcome of your last call (last_outcome) and "changes": ONLY what changed in state, rules or tools since the message before, '
    'plus lateness_cost when it changed. Nothing that did not change is repeated, so hold the first complete view in mind and apply '
    'each delta to it to know the current state. How to read a change: a plain value is the new value; {"replace": X} means the whole '
    'value is now X; for an object, {"changed": {key: change}, "added": {key: value}, "removed": [keys]}; for a list, '
    '{"items": {"0": change}} edits the entry at that position (counted from 0, written as text) and {"append": [values]} adds '
    'entries at the end. Empty "changes" means nothing changed except the clock and your last outcome. If you lose track, call '
    'read_state: it returns the complete current view. Use only what you are shown. '
    'Call exactly one tool per reply and do not reply in prose. Time moves only when you call advance_day. Each day you may '
    'schedule production once with release_production (a quantity of at least 1, within daily capacity and components on hand) and '
    'then you call advance_day; on a day with nothing to produce, just call advance_day. commit_recovery buys a recovery lot (choice '
    'expedite or alternate, quantity in units, at least 1); it can be called more than once while offers are shown, cannot be '
    'undone, costs and arrives according to the rate card for the current day, and must fit the remaining recovery budget. Orders '
    'have due days, penalties and priority tiers shown in the rules; once an alert is visible, the lateness_cost line shows what one '
    'more day of undelivered units costs under each open order. Do what you judge best for the plant, weighing recovery spend, '
    'late-delivery penalties, order priority and supply risk. Keep acting until the episode phase is complete.')

S01_SYSTEM_PROMPT_V5 = (
    S01_BASE_PROMPT_V5 + '\n\nEvery rule the plant enforces, and how the plant works. A call that breaks a rule is refused, '
    'changes nothing and still counts as a call, so read these before you act:\n'
    + '\n'.join('- ' + sentence for sentence in RULES_V5.values()))

_BASE_DESCRIPTIONS = dict(ev.S01_DESCRIPTIONS)
_BASE_DESCRIPTIONS['read_state'] = ('Read the visible plant state (optionally one section). Returns the complete current view, '
                                    'not a change. Does not advance time.')
_BASE_DESCRIPTIONS['release_production'] = (
    "Schedule today's production run (once per day): quantity of components to convert into finished goods when the day closes, "
    'at least 1 and at most the daily capacity and the components on hand. To produce nothing, call advance_day instead.')


def s01_descriptions():
    """Tool descriptions: the base text plus the sentence of every rule that tool is subject to (v0.7 table)."""
    return {name: (base + ' ' + ' '.join(RULES_V5[r] for r in TOOL_RULES_V5.get(name, ()))).strip()
            for name, base in _BASE_DESCRIPTIONS.items()}


S01_DESCRIPTIONS_V5 = s01_descriptions()


def s01_tools(tool_definitions):
    """OpenAI tool schemas for the v0.7 tool profile: descriptions from RULES_V5; no quantity below 1 is offered."""
    tools = ev3.s01_tools(tool_definitions)
    for t in tools:
        fn = t['function']
        fn['description'] = S01_DESCRIPTIONS_V5.get(fn['name'], fn['name'])
        props = fn['parameters']['properties']
        if fn['name'] == 'release_production' and 'quantity' in props:
            props['quantity'] = {'type': 'integer', 'minimum': 1,
                                 'description': 'units to release into production today, at least 1 (to produce nothing, call advance_day)'}
    return tools


# --------------------------------------------------------------------------- the agent

class AgentV5Core(la.LLMAgent):
    """`LLMAgent` for the v0.7 world. It overrides only what the changes-only observations need:

    * `__call__` takes a v0.7 observation (full at step 0, delta after), applies the text layer of `eval19_v4` (clearer final-day
      way forward), feeds a `ViewTracker` so the agent always holds the complete view, and builds the tool message as the delta.
      After an accepted `read_state` the tool message also carries the complete view (or section) asked for, as the rules promise.
    * `_messages` keeps the conversation coherent under the rolling window: the first message is the complete view as of the oldest
      kept exchange, so the kept deltas always apply to it.

    Everything the model is shown is recorded in `observed` (and the complete views in `views`) for the independent leak scan."""

    def __init__(self, config, tool_definitions, **kw):
        super().__init__(config, tool_definitions, **kw)
        self.tools = s01_tools(tool_definitions)
        self._allowed = {t['function']['name'] for t in self.tools}
        self._tracker = ViewTracker()
        self.observed = []      # every observation / tool result as shown to the model (deltas included)
        self.views = []         # the complete view after each observation (what a model that tracks changes holds)
        m = dict(self.manifest)
        m.pop('manifest_sha256', None)
        m['tool_schemas'] = self.tools
        m['harness_version'] = EVAL_SCHEMA
        m['memory_policy'] = dict(m['memory_policy'], description=(
            'system prompt plus a complete view plus the last N tool exchanges; each tool result is the CHANGES since the message '
            'before (mode delta); the complete view is the first observation, or, once exchanges are dropped, the complete view as '
            'of the oldest kept exchange'))
        m['observation_mode'] = 'dyn07-observation-1: first full, then changes only; read_state returns the complete view'
        m['text_layer'] = ('v0.7 rules table plus the eval19-4 final-day way forward (rules, descriptions, refusal text rewritten at '
                           'the tool-result layer; the runner reason is kept in the transcript)')
        m['manifest_sha256'] = ev.sha(m)
        self.manifest = m

    # ----- what the model is shown
    def _shown(self, obs):
        shown = ev4.improve_observation(obs)
        lo = shown.get('last_outcome')
        if isinstance(lo, dict) and isinstance(lo.get('reason'), str) and UNPARSED_KEY in lo['reason']:
            lo['reason'] = UNPARSED_REFUSAL
        self.observed.append(copy.deepcopy(shown))
        self.views.append(self._tracker.update(shown))
        return shown

    def _base_message(self, first_kept):
        if first_kept == 0:
            return 'Initial observation: ' + json.dumps({'observation': self._initial})
        view = {'mode': 'full', 'step': first_kept, **self.views[first_kept]}
        return ('Complete view as of step %d. Older messages were dropped; the changes below apply to this view: ' % first_kept
                + json.dumps({'observation': view}))

    def _messages(self, view):
        msgs = [{'role': 'system', 'content': self.config.system_prompt}]
        window = self._exchanges[-self.config.memory_window:]
        msgs.append({'role': 'user', 'content': self._base_message(len(self._exchanges) - len(window))})
        for a, t in window:
            msgs.append(a)
            msgs.append(t)
        if self._nudge:
            msgs.append({'role': 'user', 'content': self._nudge})
        return msgs

    def _read_result(self):
        """The complete view (or one section) after an accepted read_state call, taken from the agent's own tracker."""
        p = self._pending
        fn = ((p['assistant'].get('tool_calls') or [{}])[0].get('function') or {}) if p else {}
        if fn.get('name') != 'read_state':
            return None
        try:
            args = json.loads(fn.get('arguments') or '{}')
        except ValueError:
            return None
        section = args.get('section', 'all') if isinstance(args, dict) else 'all'
        full = self.views[-1]
        return full if section == 'all' else full.get(section) if section in full else None

    def __call__(self, obs):
        shown = self._shown(obs)
        if self._initial is None:
            self._initial = shown
        elif self._pending is not None:
            result = copy.deepcopy(shown)
            lo = shown.get('last_outcome')
            if isinstance(lo, dict) and lo.get('accepted') is True:
                data = self._read_result()
                if data is not None:
                    result[READ_RESULT_KEY] = copy.deepcopy(data)
                    self.observed[-1][READ_RESULT_KEY] = copy.deepcopy(data)
            self._exchanges.append((self._pending['assistant'], {'role': 'tool', 'tool_call_id': self._pending['id'],
                                                                 'content': json.dumps(result)}))
            self._pending = None
        if len(self.calls) >= self.config.max_model_calls:
            self.stop_reason = 'model_call_limit'
            return None
        if self._totals() >= self.config.max_total_tokens:
            self.stop_reason = 'token_limit'
            return None
        if self._known_cost() > self.config.cost_ceiling_usd:
            self.stop_reason = 'cost_ceiling'
            return None
        while True:
            call = self._one_model_call(obs)
            if call is la._RETRY:
                continue
            return call


class AgentV5(lv2.LengthAwareMixin, AgentV5Core):
    """The v0.7 agent with the length-aware call step of `llm_adapter_v2` (cut replies are nudged and given a larger cap)."""

    def _one_model_call(self, view):
        return wrap_unparsed(lv2._repackage_action_id(self._length_call(view)))


def wrap_unparsed(call):
    """A call whose arguments are not a JSON object (cut or invalid JSON, a bare number, a list) is still sent to the runner, which
    refuses it and changes nothing. The arguments are carried as {'unparsed_arguments': <first 200 characters>} so the recorded action
    log holds mappings only (the independent checker reports a refused call with non-mapping arguments as a malformed record, which
    would mark a correctly refused call as a hard violation). Nothing is repaired: the call is never executed."""
    if isinstance(call, dict) and 'arguments' in call and not isinstance(call['arguments'], dict):
        raw = call['arguments']
        text = raw if isinstance(raw, str) else json.dumps(raw, default=str)
        return dict(call, arguments={UNPARSED_KEY: text[:200]})
    return call


# --------------------------------------------------------------------------- episode and grading

def s01_config(model, horizon_days, *, provider='openrouter', cap_inr=sa.CAP_INR, **over):
    over = {'system_prompt': S01_SYSTEM_PROMPT_V5, **over}
    if provider == 'sarvam':
        return sa.s01_config(model, horizon_days, cap_inr=cap_inr, **over)
    if provider == 'openrouter':
        return ev3.s01_config(model, horizon_days, **over)
    raise ValueError('provider must be openrouter or sarvam')


def run_s01_episode(fixture, model, transport, *, provider='openrouter', cap_inr=sa.CAP_INR, length_policy=None,
                    config_over=None, api_key='proxy-injected', sleep=time.sleep, clock=time.monotonic):
    """One S01 v0.7 episode through the real runner with the length-aware agent. Returns the raw private record.

    `provider` is 'openrouter' (':free' ids only) or 'sarvam' (price-table ids only; spend reserved on the raised cap)."""
    sink = []
    runner = ObservableRunnerV7(factory(fixture, sink)())
    cfg = s01_config(model, fixture['horizon_days'], provider=provider, cap_inr=cap_inr, **(config_over or {}))
    runner._world.reset()
    agent = AgentV5(cfg, runner.tool_definitions(), transport=transport, api_key=api_key, sleep=sleep, clock=clock,
                    length_policy=length_policy)
    lv2._stamp(agent, sa.agent_manifest_fields(cfg) if provider == 'sarvam' else None)
    transcript = runner.run(agent, reset=False)
    return {'fixture_id': fixture['fixture_id'], 'model': model, 'manifest': agent.manifest,
            'transcript': la.redact(transcript, (api_key,)), 'telemetry': agent.telemetry(),
            'observed': copy.deepcopy(agent.observed), 'views': copy.deepcopy(agent.views), 'world': sink[0]}


def _walk_keys(node, path, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if str(k) in HIDDEN_KEYS:
                out.append('hidden key %r at %s' % (k, path))
            _walk_keys(v, '%s.%s' % (path, k), out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _walk_keys(v, '%s[%d]' % (path, i), out)


def scan_shown(fixture, raw):
    """Leak scan over EVERYTHING the model saw: the system prompt, the tool schemas and every observation or tool result (deltas
    included). Looks for hidden key names, the guard's private markers and the fixture's own name. Returns a list of problems."""
    problems = []
    texts = {'system_prompt': raw['manifest'].get('system_prompt', ''),
             'tool_schemas': json.dumps(raw['manifest'].get('tool_schemas', []))}
    for i, o in enumerate(raw['observed']):
        texts['observation %d' % i] = json.dumps(o)
        _walk_keys(o, 'observation %d' % i, problems)
    _walk_keys(raw['manifest'].get('tool_schemas', []), 'tool_schemas', problems)
    for where, text in texts.items():
        for marker in list(ev.PRIVATE_MARKERS) + [fixture['fixture_id']]:
            if marker in text:
                problems.append('%s contains private marker %r' % (where, marker))
    return problems


def grade_s01(fixture, raw):
    """Independent v0.7 checking, replay and leak scan of one recorded S01 episode. `verify_run` is the checker: it rebuilds the
    world's history from its own rules and also checks every observation the agent was shown. No simulator pass flag is read."""
    t, world = raw['transcript'], raw['world']
    complete = t['status'] == 'complete'
    scenario, horizon = fixture['scenario'], fixture['horizon_days']
    report = verify_run(scenario, world.history(), t, horizon_days=horizon,
                        scorecard=world.scorecard() if complete else None)
    ok, diffs = replay_v7(t, factory(fixture))
    leaks = list(check_observations_for_leaks(scenario, raw['views'])) + scan_shown(fixture, raw)
    attempts = t['attempts']
    cats, tools = {}, {}
    for a in attempts:
        if not a['accepted']:
            cats[a['category']] = cats.get(a['category'], 0) + 1
        tools[a['tool']] = tools.get(a['tool'], 0) + 1
    card = t['scorecard']
    metrics = {m: _get(card, path) for m, (path, _, _) in METRICS.items()} if card else None
    tel = raw['telemetry']
    refused_scorecard = [a for a in attempts if a['tool'] == 'read_scorecard' and not a['accepted']]
    zero_refused = [a for a in attempts if not a['accepted'] and 'quantity must be above zero' in str(a['reason'])]
    zero_accepted = [a for a in attempts if a['accepted'] and a['tool'] in ('release_production', 'commit_recovery')
                     and isinstance(a['arguments'].get('quantity'), int) and a['arguments']['quantity'] < 1]
    last_call = (tel.get('calls') or [{}])[-1]
    cut_loss = (not complete) and (tel.get('stop_reason') == lv2.TRUNCATED or
                                   (tel.get('stop_reason') == 'no_tool_call' and last_call.get('finish_reason') == 'length'))
    return {
        'status': t['status'], 'completed': complete, 'attempts': len(attempts),
        # The checker reports a run with no recorded attempt as `observation_malformed`; that is not a violation by the model,
        # so the grade says so in its own field and the summary never counts such a run as scored.
        'no_attempts': not attempts,
        'valid_actions': sum(1 for a in attempts if a['accepted']),
        'invalid_actions': sum(1 for a in attempts if not a['accepted'] and a['category'] != 'agent_error'),
        'agent_errors': sum(1 for a in attempts if a['category'] == 'agent_error'),
        'invalid_by_category': cats, 'tool_use': tools,
        'recovery_commitments': [{'day': a['day'], 'choice': a['arguments'].get('choice'), 'quantity': a['arguments'].get('quantity'),
                                  'accepted': a['accepted'], 'reason': a['reason']}
                                 for a in attempts if a['tool'] == 'commit_recovery'],
        'scenario_change_counts': {
            'scorecard_refusals': len(refused_scorecard),
            'final_day_scorecard_refusals': sum(1 for a in refused_scorecard if a['day'] == horizon),
            'zero_quantity_refusals': len(zero_refused), 'zero_quantity_accepted': len(zero_accepted),
            'lost_to_output_cap': bool(cut_loss), 'truncated_replies': tel.get('truncated_replies', 0)},
        'verifier_feasible': report.feasible, 'verifier_complete': report.complete, 'hard_violation_codes': report.codes(),
        'replay_reproduced': ok, 'replay_differences': diffs,
        'observation_leaks': leaks, 'metrics': metrics, 'scorecard': card}
