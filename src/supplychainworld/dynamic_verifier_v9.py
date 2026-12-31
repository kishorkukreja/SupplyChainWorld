"""Independent checker for S01 v0.9 episodes (issue #91, items #84, #85 and #87).

Like the v0.1 to v0.7 checkers this module imports NO simulator, baseline or runner code (an AST test enforces it). The
only package imports allowed are the earlier independent checkers (v0.4 to v0.7). It takes plain data and never trusts a
self-reported pass flag. Built beside `dynamic_verifier_v7.py`, which is not edited.

v0.9 adds, each with its own implementation of the written rule:

* RATE-CARD TABLES (#87). `check_recovery_offers` compares the offers shown to the agent with the tables this checker
  derives from the scenario and its own ledger: every row of both rate cards (day, premium, whole-dollar unit cost,
  arrival day), the budget left, and today's offer for each choice (price, arrival, units available, or none). A wrong,
  missing, extra or reordered value is a `rate_card_mismatch`.
* WORKED EXAMPLES (#85). `check_conventions` requires the stated rules to carry this checker's own copy of each worked
  example and of the `cancelled_by` sentence, word for word. A missing or altered example is a `conventions_mismatch`.
* CANCELLED_BY (#84). Every order row carries `cancelled_by`: null until units were cancelled, then `world_rule`. The
  checker derives it from its own ledger, so a row that blames the agent, or hides the world's cancellation, is a
  state mismatch.
* DAYS ARGUMENT (#84). `advance_day` may carry `days` (a whole number above zero, default 1). The checker closes days
  itself, one at a time, and stops early on its own rule (see `_days_advanced`), then requires the recorded
  `days_advanced` to equal what it worked out.

State, schema and scorecard labels are `9.0` and `dyn-scorecard-9`. All numbers PROVISIONAL, needs practitioner value.
"""
from . import dynamic_verifier_v4 as v4
from . import dynamic_verifier_v5 as v5
from . import dynamic_verifier_v6 as v6
from . import dynamic_verifier_v7 as v7

SCHEMA = '9.0'
SCORECARD_SCHEMA = 'dyn-scorecard-9'
AUTO_PREFIX = v6.AUTO_PREFIX
ScenarioError = v4.ScenarioError
Report = v4.Report
OUTCOME_WORDS = v5.OUTCOME_WORDS
expected_label = v5.expected_label
same = v6.same
_COMMANDS = v4._COMMANDS
_SELF_REPORT_KEYS = v4._SELF_REPORT_KEYS
_check_quantity_reason = v7._check_quantity_reason
reconstruct_observations = v7.reconstruct_observations
_expected_clock = v7._expected_clock
_static_rules_problems = v7._static_rules_problems
_keys = v7._keys
_TOOLS = v7._TOOLS
check_lateness_lines = v7.check_lateness_lines
expected_lateness_line = v7.expected_lateness_line
CANCELLED_BY_WORLD = 'world_rule'

# This checker's own copy of the sentences the agent must be shown (word for word).
REQUIRED_STATEMENTS = {
    'example_percent_of_value': (
        'Worked example (made-up numbers, not an order in this plant), percent_of_value: 37 undeliv'
        'ered units, unit_value 25 and penalty_rate 150 cost 37 x 25 x 150 / 10000 = 13.875, which '
        'is 13 USD for that day after rounding down.'),
    'example_fixed_per_unit': (
        'Worked example (made-up numbers, not an order in this plant), fixed_per_unit: 40 units sti'
        'll undelivered at the close of the due_day with penalty_rate 3 cost 40 x 3 = 120 USD once,'
        ' at that close, and nothing at any later close.'),
    'example_per_unit_per_day': (
        'Worked example (made-up numbers, not an order in this plant), per_unit_per_day: 40 units s'
        'hort with penalty_rate 2 cost 40 x 2 = 80 USD at every close from the due_day on; still 40'
        ' short at three closes costs 240 USD.'),
    'example_penalty_cap': (
        'Worked example (made-up numbers, not an order in this plant), penalty_cap_pct: an order of'
        ' 100 units at unit_value 25 is worth 2500 USD, so penalty_cap_pct 20 stops its penalties a'
        't 500 USD in total; a daily amount that would pass 500 USD is cut to what is left under it'
        '.'),
    'example_cancellation': (
        'Worked example (made-up numbers, not an order in this plant), cancel_after: with due_day 5'
        ' and cancel_days_after_due 2, the undelivered units are cancelled at the close of day 7, a'
        "fter that close's shipping and penalty, and the order row then shows cancelled_by world_ru"
        'le.'),
    'cancelled_by': (
        'Every order row has cancelled_by: null while nothing was cancelled, and world_rule once th'
        'e cancellation rule of its tier closed it. You have no tool that cancels an order.'),
}


def _config(raw):
    """Validate a scenario (version fields must be 9.0 when present); every malformed input is a ScenarioError."""
    if not isinstance(raw, dict):
        raw = raw.to_dict() if hasattr(raw, 'to_dict') else raw
    if not isinstance(raw, dict):
        raise ScenarioError('scenario must be a mapping')
    for k in ('schema_version', 'runtime_version'):
        if k in raw and raw[k] != SCHEMA:
            raise ScenarioError(f'{k} must be {SCHEMA} for a v0.9 scenario')
    return v6._config({k: v for k, v in raw.items() if k not in ('schema_version', 'runtime_version')})


class _LedgerV9(v7._LedgerV7):
    """The v0.7 ledger with 9.0 labels and `cancelled_by` on every order row."""

    def state(self):
        s = super().state()
        s['schema_version'] = s['runtime_version'] = SCHEMA
        s['orders'] = [{**o, 'cancelled_by': CANCELLED_BY_WORLD if o['cancelled'] > 0 else None} for o in s['orders']]
        return s

    def derived_scorecard(self):
        card = super().derived_scorecard()
        card['schema'] = SCORECARD_SCHEMA
        return card


# ------------------------------------------------------------------ what the agent is shown: tables and rules

def expected_rate_card(cfg, choice):
    """The rate card rows this checker derives: premium only, whole USD, rounded down (both choices since v0.4)."""
    card = cfg['expedite_card'] if choice == 'expedite' else cfg['alternate_card']
    return [{'day': d, 'premium_pct': p, 'unit_cost': cfg['base_unit_cost'] * p // 100, 'arrival_day': a}
            for d, p, a in card]


def _expected_today(cfg, led, choice):
    row = next((r for r in (cfg['expedite_card'] if choice == 'expedite' else cfg['alternate_card'])
                if r[0] == led.day), None)
    offer = led.offer(choice) if row is not None else None
    if offer is None:
        return None
    return {'unit_cost': offer['unit'], 'premium_pct': row[1], 'arrival_day': offer['arrival'],
            'max_units': offer['max']}


def check_recovery_offers(cfg, led, offers):
    """Problems in the offers shown at the ledger's current moment (empty list: the tables are right)."""
    if not isinstance(offers, dict):
        return ['recovery offers are not a mapping']
    problems = []
    for choice in ('expedite', 'alternate'):
        part = offers.get(choice)
        if not isinstance(part, dict):
            problems.append(f'{choice} offer is missing')
            continue
        if not same(part.get('rate_card'), expected_rate_card(cfg, choice)):
            problems.append(f'{choice} rate card differs from the scenario terms')
        if not same(part.get('today'), _expected_today(cfg, led, choice)):
            problems.append(f"{choice} offer for day {led.day} differs from the scenario terms")
    if set(offers) - {'budget_remaining', 'expedite', 'alternate'}:
        problems.append('recovery offers carry unknown fields')
    return problems


def check_conventions(conventions):
    """Problems in the stated conventions: every required sentence present and word for word equal."""
    statements = conventions.get('statements') if isinstance(conventions, dict) else None
    if not isinstance(statements, dict):
        return ['conventions are missing']
    return [f'statement {k!r} is missing or altered' for k, want in REQUIRED_STATEMENTS.items()
            if statements.get(k) != want]


# ------------------------------------------------------------------ advance_day with a days argument

def valid_days(value):
    """A `days` argument: a whole number above zero (a bool is not one)."""
    return type(value) is int and value >= 1


def _days_advanced(led, requested):
    """Close days on the checker's own ledger: up to `requested`, stopping after a close that ends the episode or after
    which a new signal or notice is visible at the next opening. Returns how many days were closed."""
    closed = 0
    while closed < requested and led.phase == 'action':
        seen = (len(led.signals), len(led.notices))
        led.close()
        closed += 1
        if led.phase != 'action' or (len(led.signals), len(led.notices)) != seen:
            break
    return closed


def _apply_attempt_v9(led, a, violations):
    """The v0.7 step, except that `advance_day` may close several days (see `_days_advanced`)."""
    if a.get('tool') != 'advance_day':
        return v7._apply_attempt(led, a, violations)
    claim, day = a.get('accepted'), a.get('day')
    args = a.get('arguments') if isinstance(a.get('arguments'), dict) else {}
    if type(claim) is not bool:
        v4._add(violations, 'malformed_event', day, 'attempt lacks a boolean accepted flag')
        return
    if not claim:
        return
    if led.phase != 'action':
        v4._add(violations, 'command_after_complete', day, 'a day was closed after the episode ended')
        return
    requested = args.get('days', 1)
    if not valid_days(requested):
        v4._add(violations, 'invalid_days', day, f'attempt {a.get("seq")}: advance_day accepted with days {requested!r}')
        requested = 1
    closed = _days_advanced(led, requested)
    got = (a.get('result') or {}).get('days_advanced') if isinstance(a.get('result'), dict) else None
    if got != closed:
        v4._add(violations, 'days_advanced_mismatch', day,
                f'attempt {a.get("seq")}: recorded days_advanced {got!r}, the ledger closed {closed}')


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

    led = _LedgerV9(cfg, horizon_days)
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
    led = _LedgerV9(cfg, horizon_days)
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
            if offers is not None:
                for problem in check_recovery_offers(cfg, led, offers):
                    v4._add(violations, 'rate_card_mismatch', day, f'attempt {i + 1}: {problem}')
            for problem in check_conventions(view['rules'].get('conventions') if isinstance(view['rules'], dict) else None):
                v4._add(violations, 'conventions_mismatch', day, f'attempt {i + 1}: {problem}')
            if not same(a.get('view_before'), view):
                v4._add(violations, 'view_before_mismatch', day, f'attempt {i + 1}: the recorded full view differs from the rebuilt one')
        _apply_attempt_v9(led, a, violations)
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



def verify_observations(scenario, transcript, *, horizon_days):
    """Check what the agent was shown against the checker's own ledger. Returns a list of violations (empty: clean).

    As the v0.7 check (changes-only observations, clock, rules, lateness line, last outcome, private fields and outcome
    wording), plus the rate-card tables, the stated worked examples and `cancelled_by`, and `advance_day` with days."""
    cfg = _config(scenario)
    violations = []
    try:
        _verify_observations(cfg, scenario, transcript, horizon_days, violations)
    except ScenarioError:
        raise
    except Exception as exc:  # noqa: BLE001 - anything unreadable is a rejection, never a crash and never clean
        v4._add(violations, 'malformed_event', None, f'unreadable observation record: {type(exc).__name__}')
    return violations


def actions_from_transcript(transcript):
    """The action log (own derivation) a run implies: accepted and refused commands with their arguments and results."""
    return v7.actions_from_transcript(transcript)


def verify_run(scenario, history, transcript, *, horizon_days, scorecard=None):
    """One call that checks a whole recorded run: the world's history and scorecard AND what the agent was shown.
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
    """The v0.7 scan over every observation; an observation that cannot be read is reported, never passed."""
    return v7.check_observations_for_leaks(scenario, observations)
