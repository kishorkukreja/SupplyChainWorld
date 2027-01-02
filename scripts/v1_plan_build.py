#!/usr/bin/env python3
"""Write a v1 plan and the document that quotes its hash (the launch gate compares the two).

    PYTHONPATH=src python scripts/v1_plan_build.py trial     # evidence/harness-bare-check/plan_v1_trial_1.json + docs/harness-v1-trial-1-plan.md
    PYTHONPATH=src python scripts/v1_plan_build.py full --costs measured.json   # after the trial: INR per episode by arm and horizon, measured

No model call, no key, no network. Merging the plan does not start a run: a run needs the owner's go for this exact hash."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import v1_plan as vp  # noqa: E402

NAMES = {'trial': ('plan_v1_trial_1.json', 'harness-v1-trial-1-plan.md'), 'trial2': ('plan_v1_trial_2.json', 'harness-v1-trial-2-plan.md'),
         'full': ('plan_v1_full_1.json', 'harness-v1-full-1-plan.md')}


def doc_text(plan, name):
    e = plan['estimate']
    lines = ['# v1 %s plan (%s)' % (plan['kind'], name), '', 'plan_sha256: `%s`' % plan['plan_sha256'], '',
             'PLAN, not a run. Merging it starts nothing; a run needs the owner\'s go for this exact hash. %s' % plan['review_status'], '', '## What it measures', plan['purpose'], '',
             '## Arms (the same limits for every arm)']
    lines += ['- %s: %s (profile `%s`)' % (a, v['label'], v['profile']) for a, v in plan['arms'].items()]
    lines += ['', '```json', json.dumps(plan['limits_equal_across_arms'], indent=1), '```', '', '## Queue (%d steps)' % plan['queue_length']]
    lines += ['- %s %s %s %s repeat %d' % (s['kind'], s['model'], s['arm'], s['fixture_id'], s['repeat']) for s in plan['queue']][:200]
    lines += ['', '## Spend (PROVISIONAL)', 'Expected Sarvam INR %.2f (range %s). %s' % (e['expected_sarvam_inr'], e['range_sarvam_inr'], e['basis']),
              plan['stops']['run_stop_rule'], 'Project total: INR 10000 across all runs (committed ledger); allowance INR %.2f was what was left when the plan was made.' % plan['spend']['allowance_inr'],
              '', '## Decision rules' if plan['kind'] == 'full' else '## Reported (descriptive only, no verdict)', '```json', json.dumps(plan['analysis'], indent=1), '```', '']
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('kind', choices=('trial', 'trial2', 'full'))
    ap.add_argument('--costs', help='JSON {arm: {"5": inr, "10": inr}} measured by the trial (full plan only)')
    ap.add_argument('--write', action='store_true')
    a = ap.parse_args(argv)
    table = None
    if a.costs:
        raw = json.loads(Path(a.costs).read_text())
        table = {arm: {int(h): float(v) for h, v in by.items()} for arm, by in raw.items()}
    plan = vp.build_plan(a.kind, ledger_total_at_plan_inr=sat.status()['spent_inr'], inr_table=table)
    name, doc = NAMES[a.kind]
    if a.write:
        (gate.CHECK / name).write_text(json.dumps(plan, indent=1, sort_keys=True) + '\n')
        (ROOT / 'docs' / doc).write_text(doc_text(plan, name))
    print(json.dumps({'plan': name, 'doc': doc, 'plan_sha256': plan['plan_sha256'], 'expected_inr': plan['estimate']['expected_sarvam_inr'], 'steps': plan['queue_length']}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
