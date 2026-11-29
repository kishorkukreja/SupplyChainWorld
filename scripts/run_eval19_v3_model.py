#!/usr/bin/env python3
"""eval19-3, one model at a time. Runs only the queue entries of ONE model from the committed, unchanged eval19-3 plan.

  PYTHONPATH=src python scripts/run_eval19_v3_model.py --model sarvam-105b --state DIR --live [--limit N]

Same refusals as run_eval19_v3.py: needs --live, the plan committed and unchanged, every frozen file matching its hash. The state
directory is shared by all models, so the Sarvam spend ledger, request allowances and stops carry over from one model to the next
and the INR cap stays one cap for the whole run. Order inside a model is the plan's order, so repeats and scenarios do not change.
No frozen file is edited: this is a new script beside run_eval19_v3.py. Business numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from supplychainworld import eval19_v3_run as er  # noqa: E402
from supplychainworld import llm_adapter as la  # noqa: E402
from supplychainworld import sarvam_adapter as sa  # noqa: E402
from supplychainworld import tracing  # noqa: E402


def filter_plan(plan, model):
    """A copy of a checked plan whose queue holds only `model`, with the hash recomputed. Raises PreflightError on an unknown model."""
    er.check_plan(plan)
    ids = [m['id'] for m in plan['models']]
    if model not in ids:
        raise er.PreflightError('model not in the plan: %r' % (model,))
    out = json.loads(json.dumps(plan))
    out['queue'] = [q for q in plan['queue'] if q['model'] == model]
    out['episodes_total'] = len(out['queue'])
    out['plan_sha256'] = er.sha_plan(out)
    return out


def run_model(plan, model, state, transports, *, keys=None, trace_client=None, limit=None, **kw):
    """Run one model's queue. Leaves plan_used.json naming the full plan, not the filtered copy."""
    sub = filter_plan(plan, model)
    try:
        return er.run(sub, state, transports, keys=keys, trace_client=trace_client, limit=limit, **kw)
    finally:
        (Path(state) / 'plan_used.json').write_text(json.dumps({'plan_sha256': plan['plan_sha256'], 'run_schema': er.RUN_SCHEMA}, indent=1, sort_keys=True) + '\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--state', required=True)
    ap.add_argument('--plan', default=str(er.PLAN_PATH))
    ap.add_argument('--limit', type=int)
    ap.add_argument('--live', action='store_true', help='allow real model calls')
    a = ap.parse_args()
    if not a.live:
        sys.exit('refusing: this makes real model calls; pass --live after the plan is committed')
    plan = json.loads(Path(a.plan).read_text())
    er.check_plan(plan)
    if not er.git_committed_clean(a.plan):
        sys.exit('the plan file is not committed, or has uncommitted changes: commit it on its own first')
    provider = {m['id']: m['provider'] for m in plan['models']}.get(a.model)
    if provider is None:
        sys.exit('model not in the plan: %r' % a.model)
    keys = {}
    if provider == 'sarvam':
        keys['sarvam'] = os.environ.get(sa.CREDENTIAL_ENV, '')
        if not keys['sarvam']:
            sys.exit('SARVAM_API_KEY is not set in this session')
    transport = lambda req: la.urllib_transport(req, timeout=120.0)  # noqa: E731
    summary = run_model(plan, a.model, a.state, {'openrouter': transport, 'sarvam': transport}, keys=keys,
                        trace_client=tracing.tracing_client(), limit=a.limit)
    print(json.dumps(summary, indent=1))


if __name__ == '__main__':
    main()
