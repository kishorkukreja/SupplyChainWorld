"""Which harness parts actually fired in one container run, read from the run's own records (not from what the stand-in meant to do).

`coverage(trial_dir)` reads a Harbor trial folder (or a copy of the files) and returns {part: {'fired': bool, 'evidence': ...}} plus a list of
parts that this run cannot exercise. Evidence comes from files the harness wrote (decision log summary, hook events, the before-hook's blocked
file, the world's record) and from the host-side counts of what the harness put in prompts and how each tool call was answered. No text of any
prompt or reply is kept. A part with no evidence is reported `fired: False`, never assumed.

Parts (advisor and whatif only in profiles that offer those tools): manager (decisions asked), plan (a plan written and shown in later prompts), skills (notes in a decision prompt), hook_after, hook_day_end,
hook_before (a blocked attempt), calculators (a calc tool answered). Not exercisable from tools: hook_error (fires only on an internal world fault,
so a model cannot trigger it; it has its own tests in test_harness_hooks).
"""
import json
from pathlib import Path

CALCULATORS = ('calc_recovery_cost', 'calc_lateness_cost', 'days_of_cover', 'safety_stock', 'reorder_point', 'eoq', 'moving_average', 'inventory')
NOT_EXERCISABLE = {'hook_error': 'fires only when the world raises an internal error; no tool call can cause that'}


def _load(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _lines(path):
    try:
        return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
    except (OSError, ValueError):
        return []


def coverage(trial_dir):
    t = Path(trial_dir)
    world = t / 'artifacts' / 'logs' / 'artifacts' / 'world'
    pi = _load(t / 'agent' / 'pi_result.json') or {}
    seen = _load(t / 'agent' / 'prompts_seen.json') or {}
    manager = pi.get('manager') or {}
    hooks = _lines(world / 'hook_events.jsonl')
    blocked = _lines(world / 'blocked_attempts.jsonl')
    results = seen.get('tool_results') or {}
    calc = {k: v['answered'] for k, v in results.items() if k.replace('mcp__world__', '') in CALCULATORS and v.get('answered')}
    out = {
        'manager': {'fired': (manager.get('decisions_asked') or 0) > 0, 'evidence': {'decisions_asked': manager.get('decisions_asked'), 'by_decision': manager.get('asked_by_decision')}},
        'plan': {'fired': bool(manager.get('plans')) and (seen.get('plan_blocks') or 0) > 0, 'evidence': {'plans': len(manager.get('plans') or []), 'prompts_with_plan': seen.get('plan_blocks')}},
        'skills': {'fired': (seen.get('skills_blocks') or 0) > 0, 'evidence': {'prompts_with_skill_notes': seen.get('skills_blocks')}},
        'hook_after': {'fired': any(h.get('hook') == 'after' for h in hooks), 'evidence': {'events': sum(1 for h in hooks if h.get('hook') == 'after')}},
        'hook_day_end': {'fired': any(h.get('hook') == 'day_end' for h in hooks), 'evidence': {'events': sum(1 for h in hooks if h.get('hook') == 'day_end')}},
        'hook_before': {'fired': bool(blocked), 'evidence': {'blocked_attempts': len(blocked), 'rules': sorted({b.get('rule') for b in blocked if isinstance(b, dict)} - {None})}},
        'calculators': {'fired': bool(calc), 'evidence': calc},
    }
    declared = set(seen.get('declared') or [])
    if 'ask_advisor' in declared:                  # parts that only some profiles have are expected only where their tool was offered to the model
        advice = _lines(world / 'advice.jsonl')
        out['advisor'] = {'fired': bool(advice) and (results.get('ask_advisor') or {}).get('answered', 0) > 0,
                          'evidence': {'answers_recorded': len(advice), 'model': sorted({a.get('model') for a in advice if isinstance(a, dict)} - {None}),
                                       'advisor_requests_at_shim': seen.get('advisor_requests')}}
    if 'calc_whatif' in declared:
        r = results.get('calc_whatif') or {}
        out['whatif'] = {'fired': r.get('answered', 0) > 0, 'evidence': {'answered': r.get('answered', 0), 'refused': r.get('refused', 0)}}
    return {'parts': out, 'not_exercisable': NOT_EXERCISABLE, 'all_fired': all(v['fired'] for v in out.values())}


if __name__ == '__main__':
    import sys
    print(json.dumps(coverage(sys.argv[1]), indent=1))
