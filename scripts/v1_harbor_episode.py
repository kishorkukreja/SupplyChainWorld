#!/usr/bin/env python3
"""One episode of a v1 arm inside a sealed Harbor container, graded by the independent checker in a separate container.

The v1 twin of `harbor_pi_episode.run_episode` (which is left as it is): the same caller-owned shim, the same unix-socket bridge, the same collection
of the verdict and the world's record, but the task comes from `v1_harbor_build.build_v1_task`. The basic arm (profile pi_bare_v9) is not a v1 profile:
it is delegated to the old function unchanged, so all three arms run through the same container, daemon, relay and checker."""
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
import harbor_pi_episode as old  # noqa: E402
import harbor_pi_run_all as runall  # noqa: E402
import v1_harbor_build as v1b  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from supplychainworld import v1_play as vp  # noqa: E402


def run_episode(fixture_id, profile, model_id, port, token, out=None, timeout_sec=1200, world_version='v09', harbor=None, advisor_model=None):
    if profile not in vp.PROFILES:
        return old.run_episode(fixture_id, profile, model_id, port, token, out, timeout_sec, world_version, harbor, advisor_model)
    harbor = harbor or os.environ.get('SCW_HARBOR_BIN') or shutil.which('harbor')
    if not harbor:
        raise RuntimeError('harbor command not found (set SCW_HARBOR_BIN)')
    fixture = next((f for f in build.fixtures('v09') if f['fixture_id'] == fixture_id), None)
    if fixture is None:
        raise ValueError('no such fixture: %s' % fixture_id)
    out = Path(out or tempfile.mkdtemp(prefix='scw-v1-harbor-'))
    sock = out / 'sock'
    sock.mkdir(parents=True, exist_ok=True)
    sock.chmod(0o777)
    task = v1b.build_v1_task(fixture, out / 'tasks', profile, advisor_model)
    env = dict(os.environ, SCW_REPO_ROOT=str(ROOT), SCW_SOCKET_DIR=str(sock), SCW_PORT=str(port), SCW_SHIM_TOKEN=token,
               SCW_MODEL_ID=model_id, SCW_TIMEOUT_SEC=str(timeout_sec), PYTHONPATH=os.pathsep.join([str(task), str(ROOT / 'src')]))
    dockerup.ensure_docker()
    try:
        proc = subprocess.run([harbor, 'run', '-p', str(task), '--agent', 'pi_harness_agent:PiHarnessAgent', '-o', str(out / 'jobs')],
                              env=env, capture_output=True, text=True, timeout=timeout_sec + 600)
        run_log = {'returncode': proc.returncode, 'stderr_tail': old._scrub(proc.stderr, token)[-2000:], 'stdout_tail': old._scrub(proc.stdout, token)[-1000:]}
    except subprocess.TimeoutExpired as exc:
        run_log = {'returncode': None, 'timed_out_after_sec': timeout_sec + 600, 'stderr_tail': old._scrub(exc.stderr, token)[-2000:]}
    (out / 'harbor_run.json').write_text(json.dumps(run_log, indent=1))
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
    res.update(harbor_returncode=run_log['returncode'], harbor_run=str(out / 'harbor_run.json'), profile=profile, trial_dir=str(trial) if trial else None,
               driver_stop=(pi or {}).get('stop'), episode_json=str(episode) if episode and episode.exists() else None)
    if not res['verdict']:
        res['reward'] = None
    return res
