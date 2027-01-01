"""Results of a v1 run as pure functions of the committed rows (no model, no network): a descriptive table per (model, arm) for the trial, and the fixed
decision rules of the full test (plan `analysis`): delivery is the gate, units on time and net cost are guardrails, no blended score.

Rules, fixed before any result: an episode that ran but was not scored counts as zero orders met in its own arm (it did not deliver); one lost to the provider
is dropped from the pair. Every threshold is PROVISIONAL, needs practitioner value. Nothing here says anything about model ability."""
import math

from . import harness_benchmark as hb
from . import v1_plan as vp

ARMS = vp.ARMS


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def episode_rows(rows):
    return [r for r in rows if isinstance(r, dict) and r.get('kind') == 'episode' and isinstance(r.get('row'), dict) and r.get('arm') in ARMS]


def all_rows(rows):
    """Probe rows count as episodes of their arm for the descriptive table (a probe is a real game) but never for a paired decision."""
    return [r for r in rows if isinstance(r, dict) and r.get('kind') in ('episode', 'probe') and isinstance(r.get('row'), dict) and r.get('arm') in ARMS]


def metric(r, name, units_required=None):
    """One episode's value of `otif_orders_met`, `units_on_time_share` or `net_cost`; None when it has no value (and is not zeroed by the rule)."""
    m = hb._metrics(r)
    if name == 'units_on_time_share':
        v = m.get('on_time_units')
        if _num(v) and units_required:
            return v / units_required
        row = r.get('row') or {}
        return 0.0 if (units_required and not row.get('scored') and not row.get('provider_loss') and not row.get('provider_limited')) else None
    return hb._metric(r, name) if name == 'otif_orders_met' else (m.get(name) if _num(m.get(name)) else None)


def _cells(rows):
    cells = {}
    for r in episode_rows(rows):
        cells.setdefault((r['model'], r['fixture_id'], r['repeat']), {}).setdefault(r['arm'], r)
    return cells


def paired(rows, arm, against, name, units=None):
    """model -> list of (arm minus against) for the cells where both arms have a value."""
    out = {}
    for (model, f, rep), by in sorted(_cells(rows).items()):
        if arm in by and against in by:
            a, b = metric(by[arm], name, (units or {}).get(f)), metric(by[against], name, (units or {}).get(f))
            if a is not None and b is not None:
                out.setdefault(model, []).append(a - b)
    return out


def estimate(diffs, rule):
    n = sum(len(v) for v in diffs.values())
    if not n:
        return {'pairs': 0, 'mean': None, 'interval': None}
    b = rule['bootstrap']
    lo, hi = hb.bootstrap_interval(diffs, b['resamples'], b['seed'], b['ci_level'])
    return {'pairs': n, 'mean': round(hb.pooled_estimate(diffs), 4), 'interval': [round(lo, 4), round(hi, 4)]}


def delivery_verdict(est, gate):
    if not est['pairs']:
        return 'inconclusive'
    lo, hi = est['interval']
    if est['mean'] >= gate['min_gain'] and lo > 0:
        return 'pass'
    if hi < gate['min_gain']:
        return 'ruled_out'
    return 'inconclusive'


def guardrail(est, name):
    """Service level fails only if clearly lower (top of the interval below 0); cost fails only if clearly dearer (bottom above 0)."""
    if not est['pairs']:
        return 'not_assessed'
    lo, hi = est['interval']
    if name == 'units_on_time_share':
        return 'fails' if hi < 0 else 'no_clear_harm_seen'
    return 'fails' if lo > 0 else 'no_clear_harm_seen'


def decide(rows, plan):
    """The full test's verdicts, in the plan's fixed order. The second comparison is decided only if the first passes; otherwise it is shown and not claimed."""
    rule = plan['analysis']
    units = plan['world']['units_required']
    result, open_next = {'comparisons': [], 'main': rule['main_comparison']}, True
    for i, c in enumerate(rule['order']):
        shown = {'arm': c['arm'], 'against': c['against'], 'claimed': open_next}
        for name in rule['reported_side_by_side']:
            est = estimate(paired(rows, c['arm'], c['against'], name, units), rule)
            shown[name] = est
        d = delivery_verdict(shown['otif_orders_met'], rule['delivery_gate'])
        shown['delivery'] = d if open_next else 'not_claimed (an earlier comparison did not pass)'
        shown['guardrails'] = {g: guardrail(shown[g], g) for g in rule['guardrails']}
        result['comparisons'].append(shown)
        open_next = open_next and d == 'pass'
    other = estimate(paired(rows, 'onestep', 'basic', 'otif_orders_met', units), rule)
    result['shown_not_claimed'] = {'onestep_minus_basic': other}
    result['blended_score'] = None
    return result


def describe(rows, plan):
    """Per (model, arm): what was spent and asked, and what was delivered. Descriptive only."""
    units = plan['world']['units_required']
    table = {}
    for r in all_rows(rows):
        d = table.setdefault(r['model'], {}).setdefault(r['arm'], {'games': 0, 'completed': 0, 'stops': {}, 'requests': [], 'input_chars': [], 'inr': [], 'advisor_asked': 0,
                                                                   'advisor_answered': 0, 'advisor_inr': 0.0, 'orders_met': [], 'units_share': [], 'net_cost': [], 'cut_replies': 0,
                                                                   'request_count_matches_shim': []})
        row = r['row']
        d['games'] += 1
        d['completed'] += 1 if row.get('completed') else 0
        key = str(r.get('stop') or 'finished')[:60]
        d['stops'][key] = d['stops'].get(key, 0) + 1
        d['requests'].append(r.get('requests', 0))
        d['input_chars'].append(r.get('request_bytes_total'))
        d['inr'].append(r.get('inr', 0.0))
        d['advisor_asked'] += r.get('advisor_requests') or 0          # asks that reached the shim; the adviser's asks are among the requests the transport saw
        d['advisor_answered'] += r.get('advisor_answered') or 0
        d['advisor_inr'] += r.get('advisor_inr') or 0.0
        d['cut_replies'] += 1 if 'length' in key or 'cut' in key else 0
        for lst, name in ((d['orders_met'], 'otif_orders_met'), (d['units_share'], 'units_on_time_share'), (d['net_cost'], 'net_cost')):
            v = metric(r, name, units.get(r['fixture_id']))
            if v is not None:
                lst.append(v)
        shim = (r.get('accounting') or {}).get(r['provider'], {}).get('requests')
        if shim is not None:
            d['request_count_matches_shim'].append(shim == r.get('requests', 0))
    out = {}
    for model, arms in table.items():
        out[model] = {}
        for arm, d in arms.items():
            mean = lambda xs: round(sum(x for x in xs if _num(x)) / max(1, sum(1 for x in xs if _num(x))), 4) if any(_num(x) for x in xs) else None
            out[model][arm] = {'games': d['games'], 'completed': d['completed'], 'stops': d['stops'], 'mean_requests': mean(d['requests']), 'mean_input_chars': mean(d['input_chars']),
                               'mean_inr': mean(d['inr']), 'advisor_asked': d['advisor_asked'], 'advisor_answered': d['advisor_answered'], 'advisor_inr': round(d['advisor_inr'], 4), 'mean_orders_met': mean(d['orders_met']),
                               'mean_units_on_time_share': mean(d['units_share']), 'mean_net_cost': mean(d['net_cost']), 'cut_replies': d['cut_replies'],
                               'request_count_equals_shim': all(d['request_count_matches_shim']) if d['request_count_matches_shim'] else None}
    return out
