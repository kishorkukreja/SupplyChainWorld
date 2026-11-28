"""Reporting over an eval19-3 state directory, version 2 (finding G4 of the six-model stress test). Reporting only.

New file beside `eval19_v3_run.py` (frozen, hashed in the committed plan), whose `summarize` is not edited. This module reads the
same private per-episode record files (`<state>/s01/*.json`) and never calls a model, the network or the world.

What it fixes, each from a finding:
* `scored` is its own count. A record is scored only if the episode completed, carries a scorecard and has at least one accepted
  action. A zero-action stopped or errored run is never scored and never counted as feasible-and-scored.
* Every record lands in exactly one of: completed, agent_stopped, agent_error, other_incomplete, not_run, unreadable. The six counts
  always add up to the number of records, so nothing disappears silently.
* net_cost is never shown alone: the same row carries otif_orders_met, service_penalties, cancelled_order_value and unit_days_late.
  Metrics are listed per episode and summarised one metric at a time. They are never blended into one number.
* Telemetry is read defensively (the record of an errored call can say requests_used 3 and http_requests 0 with cost "unknown").
  Both counters are reported under their own names. length_cut_calls, retries_429 and model_calls are counted from the calls.
* Money is not mixed: USD comes only from OpenRouter records (numeric, reported by the provider route), INR only from Sarvam records
  (`sarvam_inr_this_episode`). The USD field a Sarvam record carries is a conversion artifact and is ignored. Unknown costs are counted,
  not guessed.

All business numbers are PROVISIONAL, needs practitioner value. Nothing here is a claim about model ability.
"""
import json
import math
from pathlib import Path

SCHEMA = 'eval19-3-summary-2'
METRIC_KEYS = ('net_cost', 'otif_orders_met', 'service_penalties', 'cancelled_order_value', 'unit_days_late')
STATUS_CLASSES = ('completed', 'agent_stopped', 'agent_error', 'other_incomplete', 'not_run', 'unreadable')
UNKNOWN_MODEL = '?'


def _num(x):
    """A real finite number (int or float, not bool) or None."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def _count(x):
    """A non-negative int (not bool) or 0."""
    return x if isinstance(x, int) and not isinstance(x, bool) and x >= 0 else 0


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _finite_or_none(x):
    try:
        return x if x is None or math.isfinite(x) else None
    except (OverflowError, TypeError):
        return None


def _model_name(rec):
    m = rec.get('model')
    return m if isinstance(m, str) and m else UNKNOWN_MODEL


def classify(rec):
    """Exactly one of STATUS_CLASSES for a loaded record (any JSON value)."""
    if not isinstance(rec, dict):
        return 'unreadable'
    if 'not_run' in rec:
        return 'not_run'
    grade = rec.get('grade')
    if not isinstance(grade, dict):
        return 'unreadable'
    status = grade.get('status')
    if status == 'complete' and grade.get('completed') is True:
        return 'completed'
    if status == 'agent_error':
        return 'agent_error'
    if status == 'agent_stopped':
        return 'agent_stopped'
    return 'other_incomplete'


def is_scored(rec):
    """Completed, has a scorecard of metrics, and at least one accepted action. A zero-action run is never scored."""
    if classify(rec) != 'completed':
        return False
    grade = rec['grade']
    return _count(grade.get('valid_actions')) >= 1 and isinstance(grade.get('metrics'), dict)


def episode_metrics(rec):
    """The five reported metrics of one scored record, side by side. Missing or odd values are None, never zero."""
    metrics = _dict(_dict(rec.get('grade')).get('metrics'))
    return {k: _num(metrics.get(k)) for k in METRIC_KEYS}


def telemetry_counts(rec):
    """Per-record counters from the telemetry block, read defensively."""
    tel = _dict(rec.get('telemetry'))
    calls = [c for c in _list(tel.get('calls')) if isinstance(c, dict)]
    cut = sum(1 for c in calls if c.get('finish_reason') == 'length')
    r429 = 0
    for c in calls:
        for r in _list(c.get('retries')):
            if isinstance(r, dict) and r.get('after_status') == 429:
                r429 += 1
    usd = unknown_usd_calls = 0
    for c in calls:
        v = _num(c.get('cost_usd'))
        if v is None:
            unknown_usd_calls += 1
        else:
            usd += v
    model_calls = tel.get('model_calls')
    return {'model_calls': _count(model_calls) if _num(model_calls) is not None else len(calls),
            'http_requests': _count(tel.get('http_requests')), 'requests_used': _count(rec.get('requests_used')),
            'length_cut_calls': cut, 'truncated_stop': 1 if tel.get('stop_reason') == 'truncated' else 0, 'retries_429': r429, 'usd_known': usd, 'usd_unknown_calls': unknown_usd_calls}


def _new_row():
    row = {'records': 0, 'scored': 0, 'feasible_and_scored': 0, 'replay_reproduced_and_scored': 0, 'observation_leaks': 0,
           'model_calls': 0, 'http_requests': 0, 'requests_used': 0, 'length_cut_calls': 0, 'truncated_stops': 0, 'retries_429': 0,
           'usd': 0, 'usd_unknown_calls': 0, 'inr': 0, 'inr_unknown_episodes': 0, 'episodes': []}
    for c in STATUS_CLASSES:
        row[c] = 0
    return row


def _add(row, rec, source):
    cls = classify(rec)
    row['records'] += 1
    row[cls] += 1
    if not isinstance(rec, dict):
        return
    if cls in ('not_run', 'unreadable'):
        return
    grade = rec['grade']
    t = telemetry_counts(rec)
    for k in ('model_calls', 'http_requests', 'requests_used', 'length_cut_calls', 'retries_429'):
        row[k] += t[k]
    row['truncated_stops'] += t['truncated_stop']
    row['observation_leaks'] += 1 if grade.get('observation_leaks') else 0
    provider = rec.get('provider')
    if provider == 'sarvam':
        inr = _num(rec.get('sarvam_inr_this_episode'))
        if inr is None:
            row['inr_unknown_episodes'] += 1
        else:
            row['inr'] += inr
    else:
        row['usd'] += t['usd_known']
        row['usd_unknown_calls'] += t['usd_unknown_calls']
    if is_scored(rec):
        row['scored'] += 1
        row['feasible_and_scored'] += 1 if grade.get('verifier_feasible') is True else 0
        row['replay_reproduced_and_scored'] += 1 if grade.get('replay_reproduced') is True else 0
        row['episodes'].append(dict({'source': source, 'repeat': rec.get('repeat') if isinstance(rec.get('repeat'), int) else None,
                                     'fixture_id': rec.get('fixture_id') if isinstance(rec.get('fixture_id'), str) else None,
                                     'feasible': grade.get('verifier_feasible') is True,
                                     'replay_reproduced': grade.get('replay_reproduced') is True},
                                    **episode_metrics(rec)))


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None


def _metric_ranges(episodes):
    """One metric at a time: count, min, max, mean over the episodes that have it. Never a combined figure."""
    out = {}
    for k in METRIC_KEYS:
        vals = [e[k] for e in episodes if e[k] is not None]
        out[k] = ({'n': len(vals), 'min': min(vals), 'max': max(vals), 'mean': _finite_or_none(sum(vals) / len(vals))}
                  if vals else {'n': 0, 'min': None, 'max': None, 'mean': None})
    return out


def summarize_v2(state):
    """Summary of every record under `<state>/s01`. A missing directory gives an empty summary, never an error."""
    rows = {}
    total = _new_row()
    paths = sorted(Path(state).joinpath('s01').glob('*.json')) if Path(state).joinpath('s01').is_dir() else []
    for p in paths:
        rec = _load(p)
        model = _model_name(rec) if isinstance(rec, dict) else UNKNOWN_MODEL
        _add(rows.setdefault(model, _new_row()), rec, p.name)
        _add(total, rec, p.name)
    for row in list(rows.values()) + [total]:
        for k in ('usd', 'inr'):   # a sum of huge floats can overflow; report that as unknown, never as a fake number
            if _finite_or_none(row[k]) is None:
                row[k] = None
        row['metric_ranges'] = _metric_ranges(row['episodes'])
    return {'schema': SCHEMA, 'models': rows, 'total': total,
            'definitions': {
                'scored': 'completed, has a scorecard, at least one accepted action; zero-action runs are never scored',
                'feasible_and_scored': 'scored and the independent checker found the run feasible',
                'usd': 'OpenRouter records only, provider-reported, never mixed with INR',
                'inr': 'Sarvam records only (sarvam_inr_this_episode), never mixed with USD',
                'requests_used_vs_http_requests': 'requests_used is the guard count (retries included); http_requests is what the '
                                                  'adapter telemetry saw and can be 0 on an errored call; both are shown',
                'metrics': 'net_cost, otif_orders_met, service_penalties, cancelled_order_value and unit_days_late are reported '
                           'together and separately; they are never blended into one score'},
            'review_status': 'owner review only; every business number is PROVISIONAL, needs practitioner value'}


def check_counts(summary):
    """True if every row's six status counts add up to its records and scored <= completed. Used by tests and by callers."""
    for row in list(summary['models'].values()) + [summary['total']]:
        if sum(row[c] for c in STATUS_CLASSES) != row['records'] or row['scored'] > row['completed']:
            return False
        if row['feasible_and_scored'] > row['scored'] or row['replay_reproduced_and_scored'] > row['scored']:
            return False
    return summary['total']['records'] == sum(r['records'] for r in summary['models'].values())


def _fmt(v):
    return '-' if v is None else str(v)


def format_table(summary):
    """Plain-text report. net_cost is always printed with otif, penalties, cancelled value and unit days late."""
    lines = ['eval19-3 summary v2 (PROVISIONAL numbers; no single score; USD and INR are separate)']
    for name, r in sorted(summary['models'].items()):
        lines.append('%s: records %d | scored %d | completed %d | agent_stopped %d | agent_error %d | other_incomplete %d | '
                     'not_run %d | unreadable %d | feasible_and_scored %d' % (
                         name, r['records'], r['scored'], r['completed'], r['agent_stopped'], r['agent_error'],
                         r['other_incomplete'], r['not_run'], r['unreadable'], r['feasible_and_scored']))
        lines.append('  model_calls %d | length_cut_calls %d | truncated_stops %d | retries_429 %d | http_requests %d | requests_used %d | '
                     'USD %s (unknown calls %d) | INR %s (unknown episodes %d)' % (
                         r['model_calls'], r['length_cut_calls'], r['truncated_stops'], r['retries_429'], r['http_requests'], r['requests_used'],
                         r['usd'], r['usd_unknown_calls'], r['inr'], r['inr_unknown_episodes']))
        for e in r['episodes']:
            lines.append('  r%s %s: net_cost %s | otif %s | penalties %s | cancelled_value %s | unit_days_late %s' % (
                _fmt(e['repeat']), _fmt(e['fixture_id']), _fmt(e['net_cost']), _fmt(e['otif_orders_met']),
                _fmt(e['service_penalties']), _fmt(e['cancelled_order_value']), _fmt(e['unit_days_late'])))
    return '\n'.join(lines)
