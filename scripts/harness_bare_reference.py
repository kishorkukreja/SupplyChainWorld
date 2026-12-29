"""Build the eval19-5 reference table used by the Pi bare check plan: one row per recorded episode, read only from the committed
eval19-5 evidence (`evidence/eval19-5/results/s01/*.json`). Reporting only: no model call, no network, no edit of any evidence.

    python scripts/harness_bare_reference.py --write evidence/harness-bare-check/eval19_5_reference.json
"""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'evidence' / 'eval19-5' / 'results' / 's01'
SCHEMA = 'harness-bare-reference-1'
KEEP_METRICS = ('net_cost', 'unit_days_late', 'otif_orders_met', 'service_penalties', 'cancelled_order_value', 'on_time_units')


def row(path):
    d = json.loads(path.read_text())
    g, t = d.get('grade') or {}, d.get('telemetry') or {}
    calls = t.get('calls') or []
    first = (calls[0].get('usage') or {}) if calls else {}
    counts = g.get('scenario_change_counts') or {}
    m = g.get('metrics') or {}
    accepted = g.get('valid_actions') or 0
    return {'model': d['model'], 'provider': d['provider'], 'fixture_id': d['fixture_id'], 'repeat': d['repeat'],
            'status': g.get('status'), 'completed': bool(g.get('completed')),
            'scored': bool(g.get('completed') and g.get('scorecard') and accepted > 0),
            'calls': t.get('model_calls'), 'prompt_tokens': t.get('prompt_tokens'), 'completion_tokens': t.get('completion_tokens'),
            'first_call_prompt_tokens': first.get('prompt_tokens'), 'inr': d.get('sarvam_inr_this_episode'),
            'invalid_actions': g.get('invalid_actions'), 'valid_actions': accepted,
            'feasible': g.get('verifier_feasible'), 'replay': g.get('replay_reproduced'), 'leaks': len(g.get('observation_leaks') or []),
            'truncated_replies': counts.get('truncated_replies'), 'lost_to_output_cap': counts.get('lost_to_output_cap'),
            'final_day_scorecard_refusals': counts.get('final_day_scorecard_refusals'),
            'metrics': {k: m.get(k) for k in KEEP_METRICS} if m else None}


def build():
    files = sorted(SOURCE.glob('*.json'))
    h = hashlib.sha256()
    for p in files:
        h.update(p.name.encode() + b'\0' + hashlib.sha256(p.read_bytes()).digest())
    return {'schema': SCHEMA, 'source': 'evidence/eval19-5/results/s01/*.json (read only)', 'files': len(files),
            'source_sha256': h.hexdigest(), 'rows': [row(p) for p in files]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write')
    a = ap.parse_args()
    text = json.dumps(build(), indent=1, sort_keys=True) + '\n'
    if a.write:
        Path(a.write).write_text(text)
    else:
        print(text[:400])


if __name__ == '__main__':
    main()
