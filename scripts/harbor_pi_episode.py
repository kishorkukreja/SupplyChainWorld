"""One S01 episode of a named harness profile, run inside a sealed Harbor container, graded by the independent checker in a separate container.

This is the entry point another driver (the benchmark runner) calls instead of running the episode on the host. New file.

    run_episode(fixture_id, profile, model_id, port, token, out, timeout_sec=1200, world_version='v07', harbor=None)

The CALLER owns the model route: it starts the real `harness_model_shim.ShimServer` on 127.0.0.1:`port` with its own plan, ledger and
request log, and passes the shim's `token`. This function builds the task, bridges the container to that port through a unix socket
(the container has no network), runs one trial and returns what the checker decided plus the world's own record. No key or ledger
is read or written here, and the container never sees either. Pi and the manager run inside as the unprivileged `agent` user;
the world, the hidden scenario and the checker never do.

Returns a dict: `reward` (0 or 1: run complete and accepted by the checker, not that the policy was good), `completed`, `violations`,
the metrics (net_cost, service_penalties, on_time_units, delivered_total, otif_orders_met), `sealed` (probe found no hidden path and no
outside network), `episode_json` (path to the world's own record, for replay), `trial_dir`, and `driver_stop` (why the agent stopped,
or None). A trial that produced no verdict returns `reward: None`.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harbor_docker_up as dockerup  # noqa: E402
import harbor_pi_build as build  # noqa: E402
import harbor_pi_run_all as runall  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _scrub(text, token):
    if isinstance(text, bytes):
        text = text.decode('utf-8', 'replace')
    text = text or ''
    for secret in (token, os.environ.get('SCW_SHIM_TOKEN')):
        if secret:
            text = text.replace(secret, '***')
    return text


def run_episode(fixture_id, profile, model_id, port, token, out=None, timeout_sec=1200, world_version='v07', harbor=None, advisor_model=None):
    harbor = harbor or os.environ.get('SCW_HARBOR_BIN') or shutil.which('harbor')
    if not harbor:
        raise RuntimeError('harbor command not found (set SCW_HARBOR_BIN)')
    fixture = next((f for f in build.fixtures(world_version) if f['fixture_id'] == fixture_id), None)
    if fixture is None:
        raise ValueError('no such fixture in world version %s: %s' % (world_version, fixture_id))
    out = Path(out or tempfile.mkdtemp(prefix='scw-harbor-ep-'))
    sock = out / 'sock'
    sock.mkdir(parents=True, exist_ok=True)
    sock.chmod(0o777)
    task = build.build_task(world_version, fixture, out / 'tasks', True, profile, advisor_model)
    env = dict(os.environ, SCW_REPO_ROOT=str(ROOT), SCW_SOCKET_DIR=str(sock), SCW_PORT=str(port), SCW_SHIM_TOKEN=token,
               SCW_MODEL_ID=model_id, SCW_TIMEOUT_SEC=str(timeout_sec), PYTHONPATH=os.pathsep.join([str(task), str(ROOT / 'src')]))
    dockerup.ensure_docker()        # the daemon has died between turns before; start it if it is down (inputs are validated and the task built first)
    try:
        proc = subprocess.run([harbor, 'run', '-p', str(task), '--agent', 'pi_harness_agent:PiHarnessAgent', '-o', str(out / 'jobs')],
                              env=env, capture_output=True, text=True, timeout=timeout_sec + 600)
        run_log = {'returncode': proc.returncode, 'stderr_tail': _scrub(proc.stderr, token)[-2000:], 'stdout_tail': _scrub(proc.stdout, token)[-1000:]}
    except subprocess.TimeoutExpired as exc:
        run_log = {'returncode': None, 'timed_out_after_sec': timeout_sec + 600, 'stderr_tail': _scrub(exc.stderr, token)[-2000:]}
    (out / 'harbor_run.json').write_text(json.dumps(run_log, indent=1))      # a broken Harbor must not look like a plain cut-off
    trials = sorted((out / 'jobs').glob('*/%s__*' % task.name), key=lambda p: p.stat().st_mtime)
    got = runall.collect(out / 'jobs', task.name)
    res = runall.row(fixture_id, got)
    trial = trials[-1] if trials else None
    pi = None
    if trial is not None:
        try:
            pi = json.loads((trial / 'agent' / 'pi_result.json').read_text())
        except (OSError, ValueError):
            pi = None
    episode = trial / 'artifacts' / 'logs' / 'artifacts' / 'world' / 'episode.json' if trial is not None else None
    res.update(harbor_returncode=run_log['returncode'], harbor_run=str(out / 'harbor_run.json'), profile=profile, trial_dir=str(trial) if trial else None, driver_stop=(pi or {}).get('stop'),
               episode_json=str(episode) if episode and episode.exists() else None)
    if not res['verdict']:
        res['reward'] = None
    return res
