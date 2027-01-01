"""Run the final S01 benchmark plan (issue #150) with `harness_benchmark.BenchmarkRun`, the bare-check driver plus the profile and the pooled result.

    SCW_BARE_PLAN=plan_s01_benchmark_2.json PYTHONPATH=src python scripts/harness_benchmark_run.py [--resume RUN_ID [--takeover]] [--ack-checkpoint] [--approve-extension | --decline-extension]

The same launch checks, claim, owner go and live transports as the bare-check run (`harness_bare_gate`, `harness_live_transport`); one more check here: every file
the two profiles use must still hash to what the plan recorded. This script never writes the go file and prints no key. The run stops itself, and the committed
total ledger still bounds all spend at INR 10000 across all runs.

The extension to 5 repeats never starts on its own: when the spread says 3 repeats cannot see the owner's delta, the run pauses (status paused_checkpoint, the
state says it waits for the extension) and waits for the owner's separate yes, given by resuming with `--ack-checkpoint --approve-extension`, or
`--ack-checkpoint --decline-extension` to finish on 3 repeats. Approval on a first launch is refused."""
import argparse
from datetime import datetime, timezone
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
import harness_benchmark_episode as bee  # noqa: E402
import harness_benchmark_plan as bp  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_bare_run as run  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_live_transport as lt  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
PLAN_NAME, PLAN_DOC = 'plan_s01_benchmark_2.json', 'harness-s01-benchmark-2-plan.md'      # version 1 was the plan of the stopped run acad5deffe59
SMALL_PLAN_NAME, SMALL_PLAN_DOC = 'plan_s01_small_1.json', 'harness-s01-small-test-1-plan.md'      # the small test (issue #174), same driver


def register_plan():
    """List the benchmark plan in the launch gate's table of plans a run may start from. Done here so the bound gate file is not edited. One name is added."""
    gate.PLAN_FILES.setdefault(PLAN_NAME, PLAN_DOC)
    gate.PLAN_FILES.setdefault(SMALL_PLAN_NAME, SMALL_PLAN_DOC)
    return gate.PLAN_FILES


def benchmark_gate(env=None, plan=None):
    """The bare-check launch checks plus two: the benchmark files are the ones the plan names, and the introductory prices are not stale."""
    ok_intro, why = bp.intro_prices_check(datetime.now(timezone.utc), gate._load(gate.CONFIRMATION), plan)
    return gate.check(env) + [{'name': 'benchmark files unchanged', 'ok': bool(plan) and bp.bench_bound_ok(plan),
                               'detail': 'both profiles, the decision lists, skills, the world server and the benchmark code hash to what the plan recorded'},
                              {'name': 'introductory prices not stale', 'ok': ok_intro, 'detail': why}]


def main(argv=None, *, transports=None, env=None, world='v0.9'):
    ap = argparse.ArgumentParser()
    ap.add_argument('--resume')
    ap.add_argument('--ack-checkpoint', action='store_true')
    ap.add_argument('--approve-extension', action='store_true')
    ap.add_argument('--decline-extension', action='store_true')
    ap.add_argument('--takeover', action='store_true')
    ap.add_argument('--allow-third-attempt', action='store_true', help='the owner\'s yes to one more attempt of an episode that was cut off twice')
    ap.add_argument('--standin-urls', help='JSON {provider: http://127.0.0.1:port/...}; loopback only (tests)')
    a = ap.parse_args(argv)
    if a.standin_urls and (os.environ if env is None else env).get('SCW_ALLOW_STANDIN_TEST') != '1':
        print('STOPPED: --standin-urls runs Pi on the host and is for tests only; a real run goes through Harbor')
        return 2
    register_plan()
    plan = json.loads(gate.plan_path(env).read_text())
    if plan.get('schema') != hb.SCHEMA:
        print('STOPPED: %s is not a benchmark plan' % gate.plan_path(env).name)
        return 2
    if plan.get('route') != 'harbor':
        print('STOPPED: the plan does not name Harbor as its route; a live run only accepts Harbor')
        return 2
    world = plan.get('world_key') or world        # the small test names its world (v0.9s: the benchmark's full arm is the plan-first profile); the benchmark plan names none
    if world not in bee.WORLDS:
        print('STOPPED: the plan names a world this script does not know (%r)' % (world,))
        return 2
    harbor_run = None
    if not a.standin_urls and transports is None:
        # LIVE: every episode runs in a sealed Harbor container; there is no flag, setting or fallback that runs Pi on the host
        sys.path.insert(0, str(ROOT / 'scripts'))
        import harbor_pi_episode
        harbor_run = harbor_pi_episode.run_episode
    if transports is None:
        transports = lt.build_standin_transports(json.loads(a.standin_urls)) if a.standin_urls else lt.build_live_transports()
    keys = bare_script.choose_keys(bool(a.standin_urls), env)
    episode_fn = bee.build_episode_fn(transports, keys, Path(tempfile.mkdtemp(prefix='w', dir='/tmp')), world=world, fixtures=plan['world']['fixtures'],
                                      diag_dir=CHECK / 'diagnostics', harbor_run=harbor_run, assumed_prices=plan.get('assumed_prices'))
    driver = hb.BenchmarkRun(plan, repo=ROOT, remote=run.Remote(ROOT), episode_fn=episode_fn, reference_rows=[], ledger_path=sat.COMMITTED_LEDGER_PATH,
                             row_fn=be.row_for_decide, probe_facts_fn=be.probe_facts, resume_run_id=a.resume, ack_checkpoint=a.ack_checkpoint,
                             ack_takeover=a.takeover, allow_third_attempt=a.allow_third_attempt, extension_approved=a.approve_extension, extension_declined=a.decline_extension, gate_fn=lambda: benchmark_gate(env, plan),
                             step_check=lambda: bp.bench_bound_ok(plan),
                             price_check=lambda: bp.intro_prices_check(datetime.now(timezone.utc), gate._load(gate.CONFIRMATION), plan))

    def term(*_):
        raise KeyboardInterrupt()
    old = signal.signal(signal.SIGTERM, term)
    try:
        result = driver.run()
    except hb.MachineCutOff as exc:
        print('INTERRUPTED: %s. The run is resumable: resume it by name with --resume <run id> --takeover (the owner states the container is gone); that episode is rerun once from the start, its first spend stays counted.' % exc)
        return 3
    except run.RunStopped as exc:
        print('STOPPED: %s' % exc)
        return 2
    finally:
        signal.signal(signal.SIGTERM, old)
    print('FINISHED: %s' % result['verdict'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
