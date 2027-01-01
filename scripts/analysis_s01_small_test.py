"""Recount of the small test (run e3b4dc558f67, issue #174) from the saved records: no model call, no key.

    python scripts/analysis_s01_small_test.py [--sessions DIR_GLM DIR_NEMOTRON] [--index INDEX.tsv] [--out docs/reviews/s01-small-test-1-numbers.json]

Tables come from the committed rows.jsonl. With --sessions (the extracted episode folders the Harbor thread saved: Pi's session files, pi_result.json with the
manager's own count, the world's hook events) it also counts which parts were used during the game. Only counts are written, never a model reply."""
import argparse
import collections
import csv
import glob
import json
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'evidence' / 'harness-bare-check' / 'runs' / 'e3b4dc558f67'
DEMAND = {'s09-sudden-5d': 12, 's09-warned-delayed-10d': 12, 's09-warned-no-delay-10d': 12, 's09-multitier-cancel-10d': 16}      # units due, from the fixtures
ARMS = ('pi_bare', 'full_v3')


def rows(path=None):
    return [json.loads(l) for l in open(path or RUN / 'rows.jsonl') if l.strip()]


def short(model):
    return 'glm5.3-flash' if model.startswith('glm') else 'nemotron-3-ultra'


def tables(rs):
    eps = [r for r in rs if r['kind'] == 'episode']
    per_model, per_case = {}, {}
    for key, sel in (('model', lambda r: (short(r['model']), r['arm'])), ('case', lambda r: (short(r['model']), r['fixture_id'], r['arm']))):
        groups = collections.defaultdict(list)
        for r in eps:
            groups[sel(r)].append(r)
        for k, xs in sorted(groups.items()):
            m = [r['row']['metrics'] for r in xs]
            d = sum(DEMAND[r['fixture_id']] for r in xs)
            cell = {'episodes': len(xs), 'orders_met': sum(x['otif_orders_met'] for x in m), 'on_time_unit_share': round(sum(x['on_time_units'] for x in m) / d, 4),
                    'mean_net_cost': round(st.mean(x['net_cost'] for x in m), 3), 'mean_unit_days_late': round(st.mean(x['unit_days_late'] for x in m), 3),
                    'inr': round(sum(r['inr'] for r in xs), 4), 'requests': sum(r['requests'] for r in xs),
                    'prompt_tokens': sum(q.get('prompt_tokens', 0) for r in xs for q in r['request_log']), 'completion_tokens': sum(q.get('completion_tokens', 0) for r in xs for q in r['request_log']),
                    'cut_replies': sum(1 for r in xs for q in r['request_log'] if q.get('cut')), 'invalid_actions': sum(r['row']['invalid_actions'] for r in xs)}
            (per_model if key == 'model' else per_case)['|'.join(k)] = cell
    return {'per_model_arm': per_model, 'per_model_case_arm': per_case}


def part_usage(dirs, index):
    """Counts from the saved episode folders: the manager's own summary (pi_result.json) and the tool calls in Pi's session file."""
    idx = {r['folder']: r for r in csv.DictReader(open(index), delimiter='\t')}
    out = collections.defaultdict(lambda: {'episodes': 0, 'plan_written_on_day_1': 0, 'zero_decisions': 0, 'decisions_asked': 0, 'calls_outside_their_decision': 0,
                                           'episodes_with_calls_outside': 0, 'tool_calls': collections.Counter(), 'episodes_using_a_calculator_or_whatif': 0,
                                           'after_hook_events': 0, 'after_hook_refusals': 0})
    for root in dirs:
        for d in sorted(glob.glob(str(Path(root) / 'ep00*'))):
            meta = idx[Path(d).name]
            if meta['kind'] != 'episode' or meta['profile'] != 'full_v3':
                continue
            P = glob.glob(d + '/harbor/jobs/*/pi-*/')[0]
            mgr = json.load(open(P + 'agent/pi_result.json'))['manager']
            o = out[short(meta['model'])]
            o['episodes'] += 1
            plan = (mgr['plans'] or [{}])[0]
            o['plan_written_on_day_1'] += 1 if plan.get('day') == 1 and plan.get('kept') else 0
            o['zero_decisions'] += 1 if mgr['decisions_asked'] == 0 else 0
            o['decisions_asked'] += mgr['decisions_asked']
            o['calls_outside_their_decision'] += mgr['off_decision_calls']
            o['episodes_with_calls_outside'] += 1 if mgr['off_decision_calls'] else 0
            names = collections.Counter()
            for l in open(glob.glob(P + 'agent/pi_session/*.jsonl')[0]):
                m = (json.loads(l).get('message') or {})
                if m.get('role') == 'assistant' and isinstance(m.get('content'), list):
                    names.update((b.get('name') or b.get('toolName')) for b in m['content'] if isinstance(b, dict) and b.get('type') in ('toolCall', 'tool_use', 'tool-call'))
            o['tool_calls'].update(names)
            o['episodes_using_a_calculator_or_whatif'] += 1 if any(k.startswith('mcp__world__calc') for k in names) else 0
            for p in glob.glob(P + 'artifacts/logs/artifacts/world/hook_events.jsonl'):
                for l in open(p):
                    j = json.loads(l)
                    if j.get('hook') == 'after':
                        o['after_hook_events'] += 1
                        o['after_hook_refusals'] += 0 if j.get('accepted') else 1
    return {k: dict(v, tool_calls=dict(v['tool_calls'])) for k, v in out.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sessions', nargs='*')
    ap.add_argument('--index')
    ap.add_argument('--out')
    a = ap.parse_args()
    doc = tables(rows())
    if a.sessions:
        doc['part_usage_full_arm'] = part_usage(a.sessions, a.index)
    text = json.dumps(doc, indent=1, sort_keys=True) + '\n'
    if a.out:
        Path(a.out).write_text(text)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
