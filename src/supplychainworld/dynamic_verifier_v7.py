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
import hashlib  # noqa: F401  (kept for parity with v0.6, which derives the id-less commitment key)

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


# ------------------------------------------------------------------ ledger

class _LedgerV7(v6._LedgerV6):
    """The v0.6 ledger with 7.0 labels (stage 2 adds the quantity rule)."""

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
