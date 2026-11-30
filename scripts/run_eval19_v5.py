#!/usr/bin/env python3
"""eval19-5: plan (pre-registration), live check, run (resumable, one model or all), summary.

  PYTHONPATH=src python scripts/run_eval19_v5.py plan [--repeats 2] [--out evidence/eval19-5/plan.json]
  SARVAM_API_KEY=... PYTHONPATH=src python scripts/run_eval19_v5.py check --state DIR --live [--model ID]
  SARVAM_API_KEY=... PYTHONPATH=src python scripts/run_eval19_v5.py run --state DIR --live [--model ID] [--limit N]
                                                                       [--lift-stops-after-hours H]
  PYTHONPATH=src python scripts/run_eval19_v5.py summary --state DIR [--json]

`plan` makes no model call. Commit the plan file ON ITS OWN before any other subcommand that talks to a model. `check` and `run` need
--live and refuse to start unless the plan is committed and unchanged and every frozen file still matches its hash. `run` without
--model plays the whole queue in the plan's order (Sarvam and OpenRouter models alternate, one model after another); `run --model ID`
plays only that model's entries. The state directory is shared by every model, so the one INR ledger, the request allowances and the
breaker stops carry over from one model to the next: the INR cap stays one cap for the whole run.
Keys are read only from the environment (SARVAM_API_KEY for Sarvam models; OPENROUTER_API_KEY if set, else the sandbox proxy injects
it) and never printed or stored. Private records stay in --state (outside the repository).
Business numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from supplychainworld import eval19_v5_run as er  # noqa: E402
from supplychainworld import eval19_v5_summary as sm  # noqa: E402
from supplychainworld import llm_adapter as la  # noqa: E402
from supplychainworld import sarvam_adapter as sa  # noqa: E402
from supplychainworld import tracing_v2  # noqa: E402


def live_transport():
    return lambda req: la.urllib_transport(req, timeout=120.0)


def preflight(plan_path):
    """Load the plan and refuse unless it is committed, clean and every frozen file matches. Raises er.PreflightError."""
    try:
        plan = json.loads(Path(plan_path).read_text())
    except (OSError, ValueError):
        raise er.PreflightError('the plan file is missing or unreadable') from None
    er.check_plan(plan)
    if not er.git_committed_clean(plan_path):
        raise er.PreflightError('the plan file is not committed, or has uncommitted changes: commit it on its own first')
    return plan


def keys_for(plan, only_model):
    """Keys from the environment only. Sarvam models need SARVAM_API_KEY; the OpenRouter key is optional (proxy)."""
    models = [m for m in plan['models'] if only_model is None or m['id'] == only_model]
    keys = {}
    if any(m['provider'] == 'sarvam' for m in models):
        keys['sarvam'] = os.environ.get(sa.CREDENTIAL_ENV, '')
        if not keys['sarvam']:
            raise er.PreflightError('SARVAM_API_KEY is not set in this session')
    if os.environ.get(la.CREDENTIAL_ENV):
        keys['openrouter'] = os.environ[la.CREDENTIAL_ENV]
    return keys


def head():
    return subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['plan', 'check', 'run', 'summary'])
    ap.add_argument('--state')
    ap.add_argument('--out')
    ap.add_argument('--plan', default=str(er.PLAN_PATH))
    ap.add_argument('--repeats', type=int, default=er.DEFAULT_REPEATS)
    ap.add_argument('--model', help='run or check only this model id from the plan')
    ap.add_argument('--limit', type=int)
    ap.add_argument('--lift-stops-after-hours', type=float, help='lift breaker stops older than this many hours at start')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--live', action='store_true', help='allow real model calls')
    a = ap.parse_args(argv)
    if a.cmd == 'plan':
        plan = er.build_plan(repeats=a.repeats, git_head=head())
        out = Path(a.out) if a.out else er.PLAN_PATH
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(plan, indent=1, sort_keys=True) + '\n')
        print('wrote', out, 'episodes', plan['episodes_total'], plan['episodes_by_provider'])
        return 0
    if not a.state:
        sys.exit('--state is required')
    if a.cmd == 'summary':
        summary = sm.summarize(a.state)
        print(json.dumps(summary, indent=1) if a.json else sm.format_table(summary))
        return 0
    if not a.live:
        sys.exit('refusing: this makes real model calls; pass --live after the plan is committed')
    try:
        plan = preflight(a.plan)
        if a.model is not None and a.model not in {m['id'] for m in plan['models']}:
            raise er.PreflightError('model not in the plan: %r' % (a.model,))
        keys = keys_for(plan, a.model)
    except er.PreflightError as exc:
        sys.exit('refusing: %s' % exc)
    transports = {'openrouter': live_transport(), 'sarvam': live_transport()}
    if a.cmd == 'check':
        res = er.check_models(a.state, transports, [a.model] if a.model else None, keys=keys,
                              cap_inr=plan['spend']['sarvam']['hard_cap_inr'])
        print(json.dumps(res, indent=1))
        return 0
    summary = er.run(plan, a.state, transports, keys=keys, trace_client=tracing_v2.tracing_client(), limit=a.limit,
                     only_models=[a.model] if a.model else None, lift_stops_after_hours=a.lift_stops_after_hours)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
