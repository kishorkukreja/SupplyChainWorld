"""Independent checker for S01 v0.7 episodes (Kish's three world changes).

Like the v0.1 to v0.6 checkers this module imports NO simulator, baseline or runner code (an AST test enforces it).
The only package imports allowed are the earlier independent checkers (v0.4 for the ledger and scoring rules, v0.5 for
the opaque-label and leak checks, v0.6 for the full-state, opening-record and malformed-record checks). It takes plain
data and never trusts a self-reported pass flag.

v0.7 adds, each with its own implementation of the written rule (nothing is imported from the simulator):

* LATENESS LINE. `expected_lateness_line` works the line out from the visible contract terms and the visible order
  rows alone; `check_lateness_lines` compares every recorded line with it and flags a line that is missing, present
  too early, or wrong, and a line that carries any word about an outcome.
* NON-POSITIVE QUANTITIES. A release or a recovery whose quantity is a whole number at or below zero is illegal. A
  record that claims it was accepted is a violation, and a rejection must carry the exact reason
  `quantity must be above zero` (a rejected quantity that is not a whole number must carry `quantity must be a
  positive integer`).
* CHANGES-ONLY OBSERVATIONS. `reconstruct_observations` rebuilds the full view the agent had at every step from the
  first full observation and the changes (own implementation of the delta format), and `verify_observations` compares
  each rebuilt view with the state the checker derived itself from the recorded commands.

State, schema and scorecard labels are `7.0` and `dyn-scorecard-7`. All numbers PROVISIONAL, needs practitioner value.
"""
from copy import deepcopy

from . import dynamic_verifier_v4 as v4
from . import dynamic_verifier_v5 as v5
from . import dynamic_verifier_v6 as v6

SCHEMA = '7.0'
SCORECARD_SCHEMA = 'dyn-scorecard-7'
AUTO_PREFIX = v6.AUTO_PREFIX
ScenarioError = v4.ScenarioError
Report = v4.Report
OUTCOME_WORDS = v5.OUTCOME_WORDS
expected_label = v5.expected_label
derived_key = v6.derived_key
same = v6.same
_COMMANDS = v4._COMMANDS
_SELF_REPORT_KEYS = v4._SELF_REPORT_KEYS
REASON_NOT_POSITIVE = 'quantity must be above zero'
REASON_NOT_WHOLE = 'quantity must be a positive integer'
_CHARGED = {'percent_of_value': 'each day short, from the due day on',
            'per_unit_per_day': 'each day short, from the due day on',
            'fixed_per_unit': 'once, at the close of the due day'}


# ------------------------------------------------------------------ scenario

def _config(raw):
    """Validate a scenario (version fields must be 7.0 when present); every malformed input is a ScenarioError."""
    if not isinstance(raw, dict):
        raw = raw.to_dict() if hasattr(raw, 'to_dict') else raw
    if not isinstance(raw, dict):
        raise ScenarioError('scenario must be a mapping')
    for k in ('schema_version', 'runtime_version'):
        if k in raw and raw[k] != SCHEMA:
            raise ScenarioError(f'{k} must be {SCHEMA} for a v0.7 scenario')
    return v6._config({k: v for k, v in raw.items() if k not in ('schema_version', 'runtime_version')})


# ------------------------------------------------------------------ quantity rule

def expected_quantity_reason(quantity):
    """The reason a refused quantity must carry: a whole number at or below zero, or not a whole number at all."""
    return REASON_NOT_POSITIVE if type(quantity) is int else REASON_NOT_WHOLE


def _check_quantity_reason(quantity, reason, day, violations):
    if reason != expected_quantity_reason(quantity):
        v4._add(violations, 'refusal_reason_mismatch', day,
                f'a refused quantity {quantity!r} must carry the reason {expected_quantity_reason(quantity)!r}, not {reason!r}')


# ------------------------------------------------------------------ ledger

class _LedgerV7(v6._LedgerV6):
    """The v0.6 ledger with 7.0 labels and the v0.7 quantity rule: a quantity must be a whole number above zero."""

    def check_release(self, qty):
        if self.phase != 'action':
            return 'command_after_complete'
        if self.sched is not None:
            return 'duplicate_release'
        if type(qty) is not int or qty < 1:
            return 'invalid_quantity'
        return super().check_release(qty)

    def state(self):
        s = super().state()
        s['schema_version'] = s['runtime_version'] = SCHEMA
        return s

    def derived_scorecard(self):
        card = super().derived_scorecard()
        card['schema'] = SCORECARD_SCHEMA
        return card


# ------------------------------------------------------------------ the check

def verify_episode(scenario, history, *, horizon_days, scorecard=None, actions=None):
    """Check a recorded episode against the written rules (see module docstring). Returns the v0.4 `Report`."""
    cfg = _config(scenario)
    if type(horizon_days) is not int or horizon_days < 1:
        raise ScenarioError('horizon_days must be a positive integer')
    if any(o['due_day'] > horizon_days for o in cfg['orders']):
        raise ScenarioError('every order must fall due within the horizon')
    violations = []
    raw = scenario if isinstance(scenario, dict) else scenario.to_dict()
    label, want = raw.get('scenario_id'), expected_label(raw)
    if not v5._is_opaque(label):
        violations.append({'code': 'scenario_id_not_opaque', 'day': None,
                           'message': 'scenario_id is not an opaque scn-xxxxxxxx label'})
    elif label != want:
        violations.append({'code': 'scenario_id_mismatch', 'day': None,
                           'message': 'scenario_id is not the label derived from the visible parameters'})
    try:
        return _check(cfg, history, horizon_days, scorecard, actions, violations)
    except ScenarioError:
        raise
    except Exception as exc:  # noqa: BLE001 - anything unreadable is a rejection, never a crash and never feasible
        violations.append({'code': 'malformed_event', 'day': None,
                           'message': f'unreadable record: {type(exc).__name__}'})
        return Report(feasible=False, complete=False, violations=violations, ledger=[],
                      metrics={'unreadable_guard': True}, scorecard={}, ignored_self_reports=[])


def _check(cfg, history, horizon_days, scorecard, actions, violations):
    ignored = []
    claimed = v6._clean_history(history, violations)
    for e in claimed:
        for key in _SELF_REPORT_KEYS:
            if key in e and key not in ignored:
                ignored.append(key)
    if isinstance(scorecard, dict):
        ignored += [k for k in _SELF_REPORT_KEYS if k in scorecard and k not in ignored]

    led = _LedgerV7(cfg, horizon_days)
    for e in claimed:
        kind = e.get('kind')
        if kind not in _COMMANDS:
            continue
        day, claim_ok = e.get('day'), e.get('accepted')
        if type(claim_ok) is not bool:
            v4._add(violations, 'malformed_event', day, f'{kind} lacks boolean accepted flag')
            continue
        if day != led.day and led.phase == 'action':
            v4._add(violations, 'event_day_mismatch', day, f'{kind} recorded on day {day}, ledger is on day {led.day}')
        details = e.get('details') or {}
        if kind == 'recovery':
            code = led.check_recovery(details)
            if code is None and claim_ok:
                led.emit('recovery', led.recover(details), True)
            else:
                if code is not None and claim_ok:
                    v4._add(violations, code, day, f'accepted recovery {details!r} violates rule {code}')
                elif code is None and not claim_ok:
                    v4._add(violations, 'valid_command_rejected', day, 'legal recovery recorded as rejected')
                if code == 'invalid_quantity' and not claim_ok:
                    _check_quantity_reason(details.get('quantity'), e.get('reason'), day, violations)
                led.emit('recovery', {k: details.get(k) for k in ('choice', 'quantity', 'commit_id')}, False)
        elif kind == 'release':
            code = led.check_release(details.get('quantity'))
            if code is None and claim_ok:
                led.sched = details['quantity']
                led.emit('release', {'quantity': details['quantity']}, True)
            else:
                if code is not None and claim_ok:
                    v4._add(violations, code, day, f'accepted release of {details.get("quantity")!r} violates rule {code}')
                elif code is None and not claim_ok:
                    v4._add(violations, 'valid_command_rejected', day, 'legal release recorded as rejected')
                if code == 'invalid_quantity' and not claim_ok:
                    _check_quantity_reason(details.get('quantity'), e.get('reason'), day, violations)
                led.emit('release', {'quantity': details.get('quantity')}, False)
        else:
            if led.phase != 'action':
                if claim_ok:
                    v4._add(violations, 'command_after_complete', day, 'day closed after the episode ended')
                led.emit('close_day', {}, False)
            elif kind == 'close_day' and not claim_ok:
                v4._add(violations, 'valid_command_rejected', day, 'legal day close recorded as rejected')
                led.close()
            else:
                led.close()

    complete = led.phase == 'complete'
    exp = [e for e in led.events if e['kind'] in v6._KNOWN]
    got = [e for e in claimed if isinstance(e.get('kind'), str) and e['kind'] in v6._KNOWN]
    for e in got:
        if e.get('kind') == 'signal' and set(e.get('details') or {}) - {'level'}:
            v4._add(violations, 'signal_leak', e.get('day'), 'signal event carries more than the level')
    for i in range(max(len(exp), len(got))):
        if i >= len(got):
            v4._add(violations, 'missing_event', exp[i]['day'], f"expected {exp[i]['kind']} on day {exp[i]['day']} is absent")
            continue
        if i >= len(exp):
            v4._add(violations, 'unexpected_event', got[i].get('day'), f"recorded {got[i].get('kind')} has no basis in the ledger")
            continue
        x, y = exp[i], got[i]
        label = f"event {i} ({x['kind']})"
        opening = x['kind'] in v6._OPENING
        if x['kind'] != y.get('kind'):
            v4._add(violations, 'ledger_mismatch', x['day'], f"{label}: claimed kind {y.get('kind')}")
            continue
        if not same(x['day'], y.get('day')):
            v4._add(violations, 'receipt_timing_or_quantity' if x['kind'] == 'receipt' else 'ledger_mismatch', x['day'],
                    f"{label}: expected day {x['day']}, claimed {y.get('day')}")
        if x['kind'] != 'recovery' or x['accepted']:
            if not same(x['details'], y.get('details') if y.get('details') is not None else {}):
                if x['kind'] == 'receipt':
                    code = 'receipt_timing_or_quantity'
                elif x['kind'] == 'day_close' and not same(x['details'].get('penalties'),
                                                           (y.get('details') or {}).get('penalties')):
                    code = 'penalty_mismatch'
                elif x['kind'] == 'signal':
                    code = 'signal_leak'
                else:
                    code = 'ledger_mismatch'
                v4._add(violations, code, x['day'], f"{label}: details expected {x['details']}, claimed {y.get('details')}")
        if not same(x['accepted'], y.get('accepted')):
            v4._add(violations, 'ledger_mismatch', x['day'], f"{label}: accepted expected {x['accepted']}, claimed {y.get('accepted')}")
        if x['accepted'] and y.get('reason') is not None:
            v4._add(violations, 'ledger_mismatch', x['day'], f"{label}: an accepted record carries a reason")
        v6._diff_state(x['state'], y.get('state'), violations, x['day'], label, plain=opening)
    v6._conservation(cfg, claimed, violations)

    closed = len(led.rows)
    due_days = {o['order_id']: o['due_day'] for o in cfg['orders']}
    metrics = {'days_closed': closed, 'horizon_days': horizon_days,
               'signal_day': next((s['day'] for s in led.signals), None),
               'firm_notice_day': next((n['day'] for n in led.notices), None),
               'receipt_days': {x['lot_id']: x['arrival_day'] for x in led.lots if x['received']},
               'commitments': [dict(x) for x in led.commits], 'due_days': due_days}
    card = led.derived_scorecard() if complete else {}
    if isinstance(scorecard, dict):
        if not complete:
            v4._add(violations, 'scorecard_for_incomplete_episode', None, 'scorecard claimed before episode completed')
        else:
            a, b = {}, {}
            v4._flat('scorecard', card, a)
            v4._flat('scorecard', {k: v for k, v in scorecard.items() if k not in _SELF_REPORT_KEYS}, b)
            for key in sorted(set(a) | set(b)):
                if not same(a.get(key, '<absent>'), b.get(key, '<missing>')):
                    v4._add(violations, 'scorecard_mismatch', None,
                            f"{key}: derived {a.get(key, '<absent>')!r}, claimed {b.get(key, '<missing>')!r}")
    elif scorecard is not None:
        v4._add(violations, 'malformed_event', None, 'scorecard must be a mapping')
    if actions is not None:
        actions = v6._clean_actions(actions, violations)
        pick = lambda d: (d.get('choice'), d.get('quantity'), d.get('commit_id')) if 'choice' in d else d.get('quantity')  # noqa: E731
        mine = [(e.get('day'), e['kind'], pick(e.get('details') or {})) for e in claimed
                if e.get('kind') in ('recovery', 'release') and e.get('accepted') is True]
        theirs = []
        for a in actions:
            if a.get('kind') in ('recovery', 'release') and (a.get('result') or {}).get('accepted') is True:
                arg = a.get('arguments') or {}
                if a['kind'] == 'recovery':
                    theirs.append((a.get('day'), 'recovery', (arg.get('choice'), arg.get('quantity'),
                                                              (a.get('result') or {}).get('commit_id'))))
                else:
                    theirs.append((a.get('day'), 'release', arg.get('quantity')))
        if not same(mine, theirs):
            v4._add(violations, 'action_log_mismatch', None, 'action log and event history disagree on accepted commands')
    return Report(feasible=not violations, complete=complete, violations=violations, ledger=led.rows,
                  metrics=metrics, scorecard=card, ignored_self_reports=ignored)


# ------------------------------------------------------------------ lateness line

def expected_lateness_line(scenario, state):
    """The line this checker works out itself from the visible terms and the visible order rows (None: no alert yet)."""
    cfg = _config(scenario)
    if not (state.get('signals') or state.get('notices')):
        return None
    terms = {o['order_id']: o for o in cfg['orders']}
    rows = []
    for o in state['orders']:
        if o['status'] != 'open':
            continue
        t = terms[o['order_id']]
        left = o['quantity'] - o['delivered'] - o['cancelled']
        per_day = left * t['unit_value'] * t['penalty_rate'] // 10000 if t['penalty_type'] == 'percent_of_value' \
            else left * t['penalty_rate']
        cap = None if t['penalty_cap_pct'] is None else o['quantity'] * t['unit_value'] * t['penalty_cap_pct'] // 100
        rows.append({'order_id': o['order_id'], 'undelivered_units': left, 'penalty_per_day_late_usd': per_day,
                     'charged': _CHARGED[t['penalty_type']], 'penalty_cap_usd': cap})
    return rows


def check_lateness_lines(scenario, views):
    """Check the `lateness_cost` line of every full view ({'state', 'lateness_cost'}): absent before the first alert,
    exactly the line worked out from the visible terms afterwards, and free of outcome wording. Returns problems."""
    problems = []
    for n, v in enumerate(views):
        try:
            line, st = v.get('lateness_cost'), v['state']
            want = expected_lateness_line(scenario, st)
            if want is None:
                if line is not None:
                    problems.append(f'view {n}: lateness line shown before any alert')
                continue
            if not isinstance(line, dict) or set(line) != {'basis', 'orders'}:
                problems.append(f'view {n}: lateness line missing or malformed')
                continue
            if not same(line['orders'], want):
                problems.append(f'view {n}: lateness line differs from the penalty rule on the visible quantities')
            text = ' '.join(v5._strings(line)).lower()
            hit = next((w for w in OUTCOME_WORDS + v4.LEAK_WORDS if w in text), None)
            if hit:
                problems.append(f'view {n}: lateness line carries outcome wording {hit!r}')
        except (KeyError, TypeError, AttributeError, ValueError):
            problems.append(f'view {n}: lateness line could not be read')
    return problems


# ------------------------------------------------------------------ changes-only observations
#
# The format (own implementation, written from the stated rule, nothing imported from the runner): the first observation
# is {'mode': 'full', 'step': 0, clock, state, rules, lateness_cost, tools, last_outcome}; every later one is
# {'mode': 'delta', 'step': n, clock, last_outcome, changes: {state?, rules?, tools?}, lateness_cost?}. A change is a bare
# scalar (the new value), {'replace': value}, {'changed': {key: change}, 'added': {key: value}, 'removed': [key]} for a
# mapping, or {'items': {'position': change}, 'append': [values]} for a list.

_VIEW_KEYS = ('clock', 'state', 'rules', 'lateness_cost', 'tools', 'last_outcome')
_SECTIONS = ('state', 'rules', 'tools')
_NODE_KEYS = {'replace', 'changed', 'added', 'removed', 'items', 'append'}
_TOOLS = ('read_state', 'read_recovery_offers', 'read_scorecard', 'commit_recovery', 'release_production', 'advance_day')
_PRIVATE_KEYS = ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'oracle', 'answer', 'expected',
                 'hidden', 'private', 'verifier', 'hand_ledger', 'opening_components')


class _Bad(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def _apply_node(old, node, noops, path):
    if not isinstance(node, dict):
        new = deepcopy(node)
    else:
        if not node or set(node) - _NODE_KEYS:
            raise _Bad('observation_malformed', f'{path}: unknown or empty change')
        if 'replace' in node:
            if len(node) != 1:
                raise _Bad('observation_malformed', f'{path}: replace must stand alone')
            new = deepcopy(node['replace'])
        elif isinstance(old, dict) and not ({'items', 'append'} & set(node)):
            new = deepcopy(old)
            changed, added, removed = node.get('changed') or {}, node.get('added') or {}, node.get('removed') or []
            if not isinstance(changed, dict) or not isinstance(added, dict) or not isinstance(removed, list):
                raise _Bad('observation_malformed', f'{path}: changed and added need mappings, removed a list')
            for k, sub in changed.items():
                if k not in new:
                    raise _Bad('observation_malformed', f'{path}: change to a missing key {k!r}')
                new[k] = _apply_node(new[k], sub, noops, f'{path}.{k}')
            for k, v in added.items():
                if k in new:
                    raise _Bad('observation_malformed', f'{path}: added key {k!r} already exists')
                new[k] = deepcopy(v)
            for k in removed:
                if k not in new:
                    raise _Bad('observation_malformed', f'{path}: removed key {k!r} is missing')
                del new[k]
        elif isinstance(old, list) and not ({'changed', 'added', 'removed'} & set(node)):
            new = deepcopy(old)
            items, extra = node.get('items') or {}, node.get('append') or []
            if not isinstance(items, dict) or not isinstance(extra, list):
                raise _Bad('observation_malformed', f'{path}: items needs a mapping and append a list')
            for pos, sub in items.items():
                if not (isinstance(pos, str) and pos.isdigit() and int(pos) < len(new)):
                    raise _Bad('observation_malformed', f'{path}: change to a missing position {pos!r}')
                new[int(pos)] = _apply_node(new[int(pos)], sub, noops, f'{path}[{pos}]')
            new = new + deepcopy(extra)
        else:
            raise _Bad('observation_malformed', f'{path}: the change does not fit the value')
    if same(old, new):
        noops.append(path)
    return new


def _apply_observation(previous, obs, step, noops):
    if not isinstance(obs, dict):
        raise _Bad('observation_malformed', 'the observation is not a mapping')
    mode = obs.get('mode')
    if obs.get('step') != step or type(obs.get('step')) is not int:
        raise _Bad('observation_step_gap', f'observation step {obs.get("step")!r}, expected {step}')
    if step == 0:
        if mode != 'full':
            raise _Bad('observation_not_full_first', 'the first observation must be the full view')
        if set(obs) != {'mode', 'step', *_VIEW_KEYS}:
            raise _Bad('observation_malformed', 'the full observation carries exactly the view')
        return {k: deepcopy(obs[k]) for k in _VIEW_KEYS}
    if mode != 'delta':
        raise _Bad('observation_full_repeated', 'only the first observation may be full')
    need = {'mode', 'step', 'clock', 'last_outcome', 'changes'}
    if not need <= set(obs) or set(obs) - need - {'lateness_cost'} or not isinstance(obs['changes'], dict) \
            or set(obs['changes']) - set(_SECTIONS):
        raise _Bad('observation_malformed', 'a delta carries mode, step, clock, last_outcome, changes and maybe lateness_cost')
    full = deepcopy(previous)
    full['clock'], full['last_outcome'] = deepcopy(obs['clock']), deepcopy(obs['last_outcome'])
    for section, node in obs['changes'].items():
        full[section] = _apply_node(full[section], node, noops, section)
    if 'lateness_cost' in obs:
        if same(previous['lateness_cost'], obs['lateness_cost']):
            noops.append('lateness_cost')
        full['lateness_cost'] = deepcopy(obs['lateness_cost'])
    return full


def reconstruct_observations(transcript):
    """(full views, violations): every full view the agent had, rebuilt from the recorded observations alone."""
    violations, views = [], []
    attempts = transcript.get('attempts') if isinstance(transcript, dict) else None
    if not isinstance(attempts, list):
        v4._add(violations, 'malformed_event', None, 'transcript attempts must be a list')
        return views, violations
    previous = None
    for n, a in enumerate(attempts):
        day = a.get('day') if isinstance(a, dict) else None
        noops = []
        try:
            previous = _apply_observation(previous, a.get('observation') if isinstance(a, dict) else None, n, noops)
        except _Bad as exc:
            v4._add(violations, exc.code, day, f'attempt {n + 1}: {exc.message}')
            break
        except (KeyError, TypeError, AttributeError, ValueError, IndexError) as exc:
            v4._add(violations, 'observation_malformed', day, f'attempt {n + 1}: unreadable observation ({type(exc).__name__})')
            break
        if noops:
            v4._add(violations, 'observation_not_minimal', day,
                    f'attempt {n + 1}: the observation repeats unchanged content at ' + ', '.join(noops[:3]))
        views.append(previous)
    return views, violations


def _expected_clock(state):
    d, h, phase = state['day'], state['horizon_days'], state['phase']
    return {'current_day': d, 'horizon_days': h, 'days_remaining_after_today': h - d, 'phase': phase,
            'is_final_day': d == h, 'simulated_time': f'day {d} of {h}, {phase} phase'}


def _apply_attempt(led, a, violations):
    """Move the checker's own ledger forward by one recorded attempt, and flag a claimed acceptance it cannot allow."""
    tool, claim, day = a.get('tool'), a.get('accepted'), a.get('day')
    args = a.get('arguments') if isinstance(a.get('arguments'), dict) else {}
    if type(claim) is not bool:
        v4._add(violations, 'malformed_event', day, 'attempt lacks a boolean accepted flag')
        return
    if tool == 'commit_recovery':
        d = {'choice': args.get('choice'), 'quantity': args.get('quantity'), 'commit_id': a.get('action_id')}
        code = led.check_recovery(d)
        if claim and code is None:
            led.recover(d)
        elif claim:
            v4._add(violations, code, day, f'accepted attempt {a.get("seq")}: recovery violates rule {code}')
    elif tool == 'release_production':
        code = led.check_release(args.get('quantity'))
        if claim and code is None:
            led.sched = args['quantity']
        elif claim:
            v4._add(violations, code, day, f'accepted attempt {a.get("seq")}: release violates rule {code}')
    elif tool == 'advance_day':
        if claim and led.phase != 'action':
            v4._add(violations, 'command_after_complete', day, 'a day was closed after the episode ended')
        elif claim:
            led.close()
    elif claim and tool not in _TOOLS:
        v4._add(violations, 'unknown_tool_accepted', day, f'attempt {a.get("seq")}: an unknown tool was recorded as accepted')


def _static_rules_problems(cfg, rules):
    problems = []
    for key, want in (('capacity', cfg['daily_capacity']), ('recovery_budget', cfg['recovery_budget']),
                      ('base_unit_cost', cfg['base_unit_cost']), ('part_class', cfg['part_class']),
                      ('salvage_pct_by_class', cfg['salvage_pct_by_class']), ('tiers', cfg['tiers']),
                      ('orders', cfg['orders'])):
        if not same(rules.get(key), want):
            problems.append(key)
    return problems


def _keys(node, found):
    if isinstance(node, dict):
        for k, v in node.items():
            if any(p in str(k).lower() for p in _PRIVATE_KEYS):
                found.append(str(k))
            _keys(v, found)
    elif isinstance(node, list):
        for v in node:
            _keys(v, found)


def verify_observations(scenario, transcript, *, horizon_days):
    """Check what the agent was shown against the checker's own ledger. Returns a list of violations (empty: clean).

    Rebuilds every full view from the first full observation and the changes; then, for every step, compares it with the
    state, clock, rules, lateness line and last outcome the checker derives itself from the recorded commands, and scans
    both the changes and the rebuilt views for private fields and outcome wording."""
    cfg = _config(scenario)
    violations = []
    try:
        _verify_observations(cfg, scenario, transcript, horizon_days, violations)
    except ScenarioError:
        raise
    except Exception as exc:  # noqa: BLE001 - anything unreadable is a rejection, never a crash and never clean
        v4._add(violations, 'malformed_event', None, f'unreadable observation record: {type(exc).__name__}')
    return violations


def _verify_observations(cfg, scenario, transcript, horizon_days, violations):
    if not isinstance(transcript, dict) or not isinstance(transcript.get('attempts'), list):
        v4._add(violations, 'malformed_event', None, 'transcript attempts must be a list')
        return
    attempts = transcript['attempts']
    if not attempts:
        v4._add(violations, 'observation_malformed', None, 'a run records at least one observation, none were recorded')
        return
    views, problems = reconstruct_observations(transcript)
    violations += problems
    led = _LedgerV7(cfg, horizon_days)
    first_conventions = views[0]['rules'].get('conventions') if views else None
    first_tools = views[0]['tools'] if views else None
    for i, a in enumerate(attempts):
        if not isinstance(a, dict):
            v4._add(violations, 'malformed_event', None, 'attempts must be mappings')
            return
        if i < len(views):
            view, day = views[i], a.get('day')
            expected = led.state()
            state = view['state'] if isinstance(view['state'], dict) else {}
            for key in v6._STATE_KEYS:
                if not same(expected[key], state.get(key, '<missing>')):
                    v4._add(violations, 'observation_state_mismatch', day,
                            f'attempt {i + 1}: state.{key} rebuilt as {state.get(key, "<missing>")!r}, expected {expected[key]!r}')
            extra = sorted(str(k) for k in state if k not in v6._STATE_KEYS)
            if extra:
                v4._add(violations, 'observation_state_mismatch', day, f'attempt {i + 1}: unknown state keys ' + ', '.join(extra))
            if not same(view['clock'], _expected_clock(expected)):
                v4._add(violations, 'observation_clock_mismatch', day, f'attempt {i + 1}: the clock does not match the ledger')
            prior = attempts[i - 1] if i else None
            want_outcome = None if prior is None else {k: prior.get(k) for k in ('seq', 'tool', 'accepted', 'category', 'reason')}
            if not same(view['last_outcome'], want_outcome):
                v4._add(violations, 'last_outcome_mismatch', day, f'attempt {i + 1}: last_outcome is not the previous attempt')
            if not isinstance(view['rules'], dict) or _static_rules_problems(cfg, view['rules']) \
                    or not same(view['rules'].get('conventions'), first_conventions) or not same(view['tools'], first_tools):
                v4._add(violations, 'observation_rules_mismatch', day, f'attempt {i + 1}: rules or tools differ from the scenario terms')
            alert = bool(expected['signals'] or expected['notices'])
            offers = view['rules'].get('recovery_offers') if isinstance(view['rules'], dict) else None
            if alert != (offers is not None) or (offers is not None and not same(
                    offers.get('budget_remaining'), cfg['recovery_budget'] - expected['incremental_spend'])):
                v4._add(violations, 'observation_rules_mismatch', day, f'attempt {i + 1}: recovery offers or budget left are wrong')
            if not same(a.get('view_before'), view):
                v4._add(violations, 'view_before_mismatch', day, f'attempt {i + 1}: the recorded full view differs from the rebuilt one')
        _apply_attempt(led, a, violations)
    if views and not same((transcript.get('initial') or {}).get('view'), views[0]):
        v4._add(violations, 'initial_view_mismatch', None, 'the recorded initial view differs from the first observation')
    if attempts and 'final_state' in transcript and not same(transcript['final_state'], led.state()):
        v4._add(violations, 'final_state_mismatch', None, 'the recorded final state differs from the ledger after the recorded commands')
    for message in check_lateness_lines(scenario, views):
        v4._add(violations, 'lateness_line_mismatch', None, message)
    for message in check_observations_for_leaks(scenario, [
            {'state': v['state'], 'rules': v['rules'], 'lateness_cost': v['lateness_cost'], 'last_outcome': v['last_outcome']}
            for v in views]):
        v4._add(violations, 'observation_leak', None, message)
    for i, a in enumerate(attempts[:len(views)]):                     # the raw changes, not only the rebuilt views
        obs, found = a['observation'], []
        _keys(obs, found)
        for k in found:
            v4._add(violations, 'observation_leak', a.get('day'), f'attempt {i + 1}: private field name {k!r} in an observation')
        if not views[i]['state'].get('notices'):
            text = ' '.join(v5._strings(obs)).lower()
            hit = next((w for w in OUTCOME_WORDS + v4.LEAK_WORDS if w in text), None)
            if hit:
                v4._add(violations, 'observation_leak', a.get('day'), f'attempt {i + 1}: outcome wording {hit!r} before the firm notice')


def actions_from_transcript(transcript):
    """The action log (own derivation) a run implies: accepted and refused commands with their arguments and results."""
    kinds = {'commit_recovery': 'recovery', 'release_production': 'release'}
    return [{'day': a['day'], 'kind': kinds[a['tool']], 'arguments': a['arguments'], 'result': a['result']}
            for a in transcript['attempts'] if a.get('tool') in kinds]


def verify_run(scenario, history, transcript, *, horizon_days, scorecard=None):
    """One call that checks a whole recorded run: the world's history and scorecard (v0.6 checks, with the v0.7 quantity
    rule) AND what the agent was shown (the changes-only observations, the lateness line, the clock, the last outcome).
    Returns the usual `Report`; `feasible` is false when either part has a violation."""
    try:
        actions = actions_from_transcript(transcript)
    except (KeyError, TypeError, AttributeError):
        actions = []
    report = verify_episode(scenario, history, horizon_days=horizon_days, scorecard=scorecard, actions=actions)
    report.violations = report.violations + verify_observations(scenario, transcript, horizon_days=horizon_days)
    report.feasible = not report.violations
    return report


def check_observations_for_leaks(scenario, observations):
    """The v0.6 scan (opaque id, private keys, outcome wording before the firm notice) over every observation, plus the
    lateness line scan; an observation that cannot be read is reported, never passed."""
    try:
        leaks = list(v6.check_observations_for_leaks(scenario, observations))
        leaks += check_lateness_lines(scenario, [o for o in observations if isinstance(o, dict) and 'lateness_cost' in o])
        return leaks
    except ScenarioError:
        raise
    except Exception:  # noqa: BLE001
        return ['observations are malformed: the leak scan could not read them']
