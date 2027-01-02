#!/usr/bin/env python3
"""Run a committed v1 plan (the trial or the full test) through `v1_run.V1Run`, every episode in a sealed Harbor container.

    SCW_BARE_PLAN=plan_v1_trial_1.json PYTHONPATH=src python scripts/v1_run.py [--resume RUN_ID [--takeover]]

The same launch checks, claim, owner go and live transports as the other plans (`harness_bare_gate`, `harness_live_transport`); one more check here: every file the v1 arms
use must still hash to what the plan recorded. This script never writes the go file and prints no key. The trial stops itself at the plan's run stop (INR 40) and reports.
After the run (also after a stop) the Langfuse export runs as a last step from the saved logs; a failed export changes nothing about the run or its exit code, and
episodes of withheld routes are never sent (`langfuse_run_export`)."""
import argparse
import json
import os
import signal
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_bare_episode as be  # noqa: E402
import harness_bare_run as bare_script  # noqa: E402
import v1_benchmark_episode as vbe  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_bare_run as run  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_live_transport as lt  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import langfuse_run_export as lfx  # noqa: E402
from supplychainworld import v1_plan as vp  # noqa: E402
from supplychainworld import v1_run as v1run  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
PLANS = {'plan_v1_trial_1.json': 'harness-v1-trial-1-plan.md', 'plan_v1_trial_2.json': 'harness-v1-trial-2-plan.md', 'plan_v1_full_1.json': 'harness-v1-full-1-plan.md'}


def register_plans():
    """Adds the v1 plans that are committed to the gate's list of plans a run may start from. Only files that exist: the list is process-wide, and another test that walks it
    (test_harness_bare_nvidia) must never meet a plan that is not there."""
    for name, doc in PLANS.items():
        if (CHECK / name).is_file():
            gate.PLAN_FILES.setdefault(name, doc)


def v1_gate(env=None, plan=None):
    return gate.check(env) + [{'name': 'v1 files unchanged', 'ok': bool(plan) and vp.bound_ok(plan), 'detail': 'the v1 code, decision list and skills hash to what the plan recorded'}]


def main(argv=None, *, transports=None, env=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--resume')
    ap.add_argument('--takeover', action='store_true')
    ap.add_argument('--ack-checkpoint', action='store_true')
    ap.add_argument('--standin-urls', help='JSON {provider: http://127.0.0.1:port/...}; loopback only (tests)')
    a = ap.parse_args(argv)
    if a.standin_urls and (os.environ if env is None else env).get('SCW_ALLOW_STANDIN_TEST') != '1':
        print('STOPPED: --standin-urls runs Pi on the host and is for tests only; a real run goes through Harbor')
        return 2
    register_plans()
    plan = json.loads(gate.plan_path(env).read_text())
    if plan.get('schema') != vp.SCHEMA or plan.get('route') != 'harbor':
        print('STOPPED: %s is not a v1 plan that names Harbor' % gate.plan_path(env).name)
        return 2
    harbor_run = None
    if not a.standin_urls and transports is None:
        import v1_harbor_episode           # LIVE: every episode in a sealed Harbor container, for all three arms; there is no host fallback
        harbor_run = v1_harbor_episode.run_episode
    if transports is None:
        transports = lt.build_standin_transports(json.loads(a.standin_urls)) if a.standin_urls else lt.build_live_transports()
    keys = bare_script.choose_keys(bool(a.standin_urls), env)
    diag = CHECK / 'diagnostics'
    episode_fn = vbe.build_episode_fn(transports, keys, Path(tempfile.mkdtemp(prefix='w', dir='/tmp')), diag_dir=diag, harbor_run=harbor_run)
    driver = v1run.V1Run(plan, repo=ROOT, remote=run.Remote(ROOT), episode_fn=episode_fn, reference_rows=[], ledger_path=sat.COMMITTED_LEDGER_PATH, row_fn=be.row_for_decide,
                         probe_facts_fn=be.probe_facts, resume_run_id=a.resume, ack_checkpoint=a.ack_checkpoint, ack_takeover=a.takeover, gate_fn=lambda: v1_gate(env, plan),
                         step_check=lambda: vp.bound_ok(plan))

    def term(*_):
        raise KeyboardInterrupt()
    old = signal.signal(signal.SIGTERM, term)
    code = 0
    try:
        result = driver.run()
        print('FINISHED: %s' % result['verdict'])
    except hb.MachineCutOff as exc:
        print('INTERRUPTED: %s. Resume by name with --resume <run id> --takeover once the owner states the container is gone.' % exc)
        code = 3
    except run.RunStopped as exc:
        print('STOPPED: %s' % exc)
        code = 2
    finally:
        signal.signal(signal.SIGTERM, old)
        if driver.state:
            try:
                lfx.report_after_run(driver.run_dir, diag, driver.state['run_id'])      # never raises, never changes the exit code
            except Exception:  # noqa: BLE001
                pass
    return code


if __name__ == '__main__':
    sys.exit(main())
