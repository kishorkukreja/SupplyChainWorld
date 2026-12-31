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
import json
from copy import deepcopy

from .agent_runner import _diff, _ReplayedAgentError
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


# ----------------------------------------------------------------------------- changes-only observations
#
# The agent is shown a full view once (step 0) and after that only the changes since the view before. A change is a
# small tree: a bare scalar is the new value; a mapping with `replace` is a new whole value; a mapping with `changed`,
# `added`, `removed` edits a mapping; a mapping with `items` (by position, as text) and `append` edits a list. The
# clock and the last outcome are always shown. The lateness line is shown whole whenever it changed. The checker
# (`dynamic_verifier_v7`) has its OWN implementation of this format and rebuilds every view from the record.

OBSERVATION_FORMAT = 'dyn07-observation-1'
VIEW_KEYS = ('clock', 'state', 'rules', 'lateness_cost', 'tools', 'last_outcome')
CHANGING_SECTIONS = ('state', 'rules', 'tools')
_NODE_KEYS = frozenset({'replace', 'changed', 'added', 'removed', 'items', 'append'})


def _same(a, b):
    """Strict equality: same types all the way down (True is not 1)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _leaf(new):
    return {'replace': deepcopy(new)} if isinstance(new, (dict, list)) else new


def diff_node(old, new):
    """The change that turns `old` into `new` (call only when they differ)."""
    if isinstance(old, dict) and isinstance(new, dict):
        node = {}
        changed = {k: diff_node(old[k], new[k]) for k in new if k in old and not _same(old[k], new[k])}
        added = {k: deepcopy(new[k]) for k in new if k not in old}
        removed = [k for k in old if k not in new]
        if changed:
            node['changed'] = changed
        if added:
            node['added'] = added
        if removed:
            node['removed'] = removed
        return node
    if isinstance(old, list) and isinstance(new, list) and len(new) >= len(old):
        node = {}
        items = {str(i): diff_node(old[i], new[i]) for i in range(len(old)) if not _same(old[i], new[i])}
        if items:
            node['items'] = items
        if len(new) > len(old):
            node['append'] = deepcopy(new[len(old):])
        return node
    return _leaf(new)


def apply_node(old, node):
    """Apply a change to a value; raises ValueError on anything that does not fit (a damaged change is never guessed at)."""
    if not isinstance(node, dict):
        return deepcopy(node)
    if not node or set(node) - _NODE_KEYS:
        raise ValueError('unknown or empty change')
    if 'replace' in node:
        if len(node) != 1:
            raise ValueError('replace stands alone')
        return deepcopy(node['replace'])
    if isinstance(old, dict) and not ({'items', 'append'} & set(node)):
        out = deepcopy(old)
        for k, sub in (node.get('changed') or {}).items():
            if k not in out:
                raise ValueError(f'change to a missing key {k!r}')
            out[k] = apply_node(out[k], sub)
        for k, v in (node.get('added') or {}).items():
            if k in out:
                raise ValueError(f'added key {k!r} already exists')
            out[k] = deepcopy(v)
        for k in node.get('removed') or []:
            if k not in out:
                raise ValueError(f'removed key {k!r} is missing')
            del out[k]
        return out
    if isinstance(old, list) and not ({'changed', 'added', 'removed'} & set(node)):
        out = deepcopy(old)
        for pos, sub in (node.get('items') or {}).items():
            if not (isinstance(pos, str) and pos.isdigit() and int(pos) < len(out)):
                raise ValueError(f'change to a missing position {pos!r}')
            out[int(pos)] = apply_node(out[int(pos)], sub)
        extra = node.get('append') or []
        if not isinstance(extra, list):
            raise ValueError('append needs a list')
        return out + deepcopy(extra)
    raise ValueError('change does not fit the value')


def make_observation(previous, full, step):
    """What the agent is shown: the whole view at step 0, otherwise only what changed since `previous` (the full view
    shown at the step before)."""
    if previous is None:
        if step != 0:
            raise ValueError('only step 0 can be shown in full')
        return {'mode': 'full', 'step': 0, **deepcopy(full)}
    obs = {'mode': 'delta', 'step': step, 'clock': deepcopy(full['clock']),
           'last_outcome': deepcopy(full['last_outcome']), 'changes': {}}
    for section in CHANGING_SECTIONS:
        if not _same(previous[section], full[section]):
            obs['changes'][section] = diff_node(previous[section], full[section])
    if not _same(previous['lateness_cost'], full['lateness_cost']):
        obs['lateness_cost'] = deepcopy(full['lateness_cost'])
    return obs


def apply_observation(previous, obs):
    """The full view an observation stands for, given the full view before it (None for the first)."""
    if not isinstance(obs, dict) or obs.get('mode') not in ('full', 'delta'):
        raise ValueError('observation needs a mode of full or delta')
    if obs['mode'] == 'full':
        if previous is not None or obs.get('step') != 0:
            raise ValueError('a full observation is only the first one (step 0)')
        if set(obs) != {'mode', 'step', *VIEW_KEYS}:
            raise ValueError('a full observation carries exactly the view')
        return {k: deepcopy(obs[k]) for k in VIEW_KEYS}
    if previous is None:
        raise ValueError('the first observation must be full')
    if set(obs) - {'mode', 'step', 'clock', 'last_outcome', 'changes', 'lateness_cost'} \
            or not {'mode', 'step', 'clock', 'last_outcome', 'changes'} <= set(obs):
        raise ValueError('a delta carries mode, step, clock, last_outcome, changes and optionally lateness_cost')
    if not isinstance(obs['changes'], dict) or set(obs['changes']) - set(CHANGING_SECTIONS):
        raise ValueError('changes may only name state, rules or tools')
    full = deepcopy(previous)
    full['clock'], full['last_outcome'] = deepcopy(obs['clock']), deepcopy(obs['last_outcome'])
    for section, node in obs['changes'].items():
        full[section] = apply_node(full[section], node)
    if 'lateness_cost' in obs:
        full['lateness_cost'] = deepcopy(obs['lateness_cost'])
    return full


class ViewTracker:
    """What an agent (or a script) keeps so it can read changes-only observations: feed it each observation in order and
    it returns the full view. It refuses a missing, repeated or reordered observation."""

    def __init__(self):
        self._full, self._step = None, 0

    def update(self, obs):
        if not isinstance(obs, dict) or obs.get('step') != self._step:
            raise ValueError('observation out of order')
        self._full = apply_observation(self._full, obs)
        self._step += 1
        return deepcopy(self._full)


def reconstruct_views(transcript):
    """Every full view the agent had, rebuilt from the recorded observations alone."""
    tracker, views = ViewTracker(), []
    for a in transcript['attempts']:
        views.append(tracker.update(a['observation']))
    return views


class ObservableRunnerV7(ObservableRunnerV6):
    def __init__(self, world: OperationalWorldV7, *, granted=('read', 'commit', 'advance'),
                 max_attempts_per_day=MAX_ATTEMPTS_PER_DAY, max_total_attempts=MAX_TOTAL_ATTEMPTS):
        if not isinstance(world, OperationalWorldV7):
            raise TypeError('world must be an OperationalWorldV7')
        super().__init__(world, granted=granted, max_attempts_per_day=max_attempts_per_day,
                         max_total_attempts=max_total_attempts)

    def _reset_log(self):
        super()._reset_log()
        self._baseline, self._step = None, 0

    def _observe(self):
        """The next observation for the agent: full the first time, the changes since the last one afterwards."""
        full = self.view()
        obs = make_observation(self._baseline, full, self._step)
        self._baseline, self._step = full, self._step + 1
        return obs

    def attempt(self, call, _observation=None):
        """Execute one tool call and append a chronological attempt record (the observation the agent was shown and the
        complete view before the call are both recorded; the complete view is for the audit, the agent saw the first)."""
        if not isinstance(call, dict):
            call = {'tool': None, 'arguments': {}}
        observation = _observation if _observation is not None else self._observe()
        view_before = self.view()
        state = view_before['state']
        snap_before = deepcopy(state)
        refusal = self._validate(call, state)
        if refusal:
            result = {'accepted': False, 'reason': refusal[1]}
            category = refusal[0]
        else:
            result = self._execute(call, state)
            category = None if result.get('accepted') else self._category(result.get('reason'))
        action_id = call.get('action_id')
        if isinstance(action_id, str) and action_id:
            self._action_ids.add(action_id)
        self._day_attempts[state['day']] = self._day_attempts.get(state['day'], 0) + 1
        snap_after = self._world.snapshot()
        try:
            arguments = json.loads(json.dumps(call.get('arguments', {})))
        except (TypeError, ValueError):
            arguments = {'unserializable': repr(call.get('arguments'))}
        record = {'seq': len(self._attempts) + 1, 'day': state['day'],
                  'tool': call.get('tool') if isinstance(call.get('tool'), str) else repr(call.get('tool')),
                  'arguments': arguments, 'action_id': action_id if isinstance(action_id, str) else None,
                  'accepted': bool(result.get('accepted')), 'category': category,
                  'reason': result.get('reason'), 'result': deepcopy(result),
                  'view_before': view_before, 'observation': observation,
                  'state_changes': _diff(snap_before, snap_after),
                  'events': self._new_events()}
        self._attempts.append(record)
        self._last_outcome = {'seq': record['seq'], 'tool': record['tool'], 'accepted': record['accepted'],
                              'category': category, 'reason': record['reason']}
        return record

    def run(self, agent, *, reset=True):
        """Drive `agent(observation) -> call | None` until completion or failure. The agent is shown the first
        observation in full and every later one as the changes since the one before (`ViewTracker` rebuilds the view)."""
        if reset:
            self._world.reset()
        self._reset_log()
        self._cursor = 0
        self._initial = {'view': self.view(), 'events': self._new_events()}
        self._status = 'running'
        while True:
            if self._world.snapshot()['phase'] == 'complete':
                self._status = 'complete'
                break
            if len(self._attempts) >= self._total:
                self._status = 'attempt_budget_exhausted'
                break
            observation = self._observe()
            try:
                call = agent(deepcopy(observation))
            except Exception as exc:  # noqa: BLE001 - failure history is a requirement
                text = str(exc) if isinstance(exc, _ReplayedAgentError) else f'{type(exc).__name__}: {exc}'
                full = self.view()
                self._attempts.append({'seq': len(self._attempts) + 1, 'day': full['state']['day'],
                                       'tool': None, 'arguments': {}, 'action_id': None, 'accepted': False,
                                       'category': 'agent_error', 'reason': text,
                                       'result': {'accepted': False, 'reason': text}, 'view_before': full,
                                       'observation': observation, 'state_changes': {}, 'events': []})
                self._status = 'agent_error'
                break
            if call is None:
                self._status = 'agent_stopped'
                break
            self.attempt(call, _observation=observation)
        return self.transcript()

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
        out['observation_format'] = OBSERVATION_FORMAT
        return out


def scripted_policy_v7(policy):
    """The v0.6 scripted policy, except that it reads changes-only observations through a `ViewTracker` (so it works
    from the first full view plus the changes, exactly like any other agent) and never sends a release of zero: a day
    with nothing to produce is just advanced (v0.7 refuses a release that is not above zero). Outcomes are the v0.6
    outcomes."""
    inner = scripted_policy_v6(policy)
    tracker = ViewTracker()

    def agent(observation):
        call = inner(tracker.update(observation))
        if call and call['tool'] == 'release_production' and call['arguments']['quantity'] < 1:
            return {'tool': 'advance_day', 'arguments': {}}
        return call

    return agent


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
