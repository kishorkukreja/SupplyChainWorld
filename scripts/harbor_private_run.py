#!/usr/bin/env python3
"""Play the private validation cases through Harbor with a STAND-IN model and write only aggregates.

  SCW_LANGFUSE=0 SCW_UNSEEN_SEED=... python scripts/harbor_private_run.py --seed-env SCW_UNSEEN_SEED --store /private/set \
      --profile pi_bare_v9 --profile full_v4_v9 --standin play --aggregate /private/aggregate.json

Refuses to start unless tracing is off in three independent ways (see `unseen_run_v9.assert_tracing_off`). The private
cases are read from the private store, each trial is built in a fresh 0700 work folder outside the repository and the
shared project folder, and the folder is deleted when the run ends. The only output is the aggregate JSON and one line
on stdout with counts. Live models are not enabled here: a live private run needs its own costed plan and the owner's go.
Needs Docker and the harbor command (the script checks and stops cleanly if they are missing).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]

from supplychainworld import unseen_cases_v9 as uc, unseen_run_v9 as ur  # noqa: E402
from supplychainworld.lineage import PrivateStore  # noqa: E402

WORLD_VERSION = 'v09'


def harbor_trial(harbor, standin, jobs_keep=None):
    """A `run_trial` that builds the Harbor task for one private case and profile and reads the checker's verdict."""
    import harbor_docker_up as dockerup
    import harbor_pi_build as build
    import harbor_pi_run_all as runall

    def run_trial(case, profile, workdir):
        dockerup.ensure_docker()
        fixture = {'fixture_id': case['case_id'], 'horizon_days': case['horizon_days'], 'disruption_class': 'private',
                   'scenario': case['scenario']}
        tmp = Path(tempfile.mkdtemp(prefix='t-', dir=workdir))
        try:
            task = build.build_task(WORLD_VERSION, fixture, tmp / 'tasks', True, profile)
            hidden = task / 'environment' / 'world' / build.WORLD_VERSIONS[WORLD_VERSION]['fixture_file']
            hidden.write_text(json.dumps({'fixtures': [fixture]}))          # the task's world holds only this private case
            sock = tmp / 'sock'
            sock.mkdir()
            sock.chmod(0o777)
            env = dict(os.environ, SCW_STANDIN=standin, SCW_REPO_ROOT=str(ROOT), SCW_SOCKET_DIR=str(sock),
                       PYTHONPATH=os.pathsep.join([str(task), str(ROOT / 'src')]))
            subprocess.run([harbor, 'run', '-p', str(task), '--agent', 'pi_harness_agent:PiHarnessAgent', '-o', str(tmp / 'jobs')],
                           env=env, capture_output=True, text=True, timeout=1800)
            row = runall.row(case['case_id'], runall.collect(tmp / 'jobs', task.name))
            return {'verdict': row['verdict'], 'completed': row['completed'], 'otif_orders_met': row['otif_orders_met'],
                    'net_cost': row['net_cost']}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return run_trial


def main(argv=None, run_trial=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--seed-env', required=True)
    ap.add_argument('--store', required=True)
    ap.add_argument('--profile', action='append', required=True)
    ap.add_argument('--standin', required=True, choices=('play', 'idle', 'cover', 'slow'))
    ap.add_argument('--repeats', type=int, default=1)
    ap.add_argument('--aggregate', required=True)
    ap.add_argument('--harbor', default=os.environ.get('SCW_HARBOR_BIN') or shutil.which('harbor'))
    a = ap.parse_args(argv)
    work = None
    try:
        ur.assert_tracing_off()
        seed = os.environ.get(a.seed_env)
        if not seed:
            raise uc.SpecError('seed variable not set')
        ur.assert_private_path(a.store, ROOT)
        ur.assert_private_path(Path(a.aggregate).parent, ROOT)
        store = PrivateStore(a.store, ROOT)
        cases, _answers = uc.load_private(store)
        fingerprint = uc.set_fingerprint(cases, seed)
        if run_trial is None:
            if not a.harbor:
                raise uc.SpecError('harbor command not found')
            run_trial = harbor_trial(a.harbor, a.standin)
        work = Path(tempfile.mkdtemp(prefix='scw-private-run-'))
        work.chmod(0o700)
        ur.assert_private_path(work, ROOT)
        agg = ur.run_private(cases, a.profile, run_trial, workdir=work, repeats=a.repeats)
        agg.update(fingerprint=fingerprint, standin=a.standin, profile_names=list(a.profile))
        ur.write_aggregate(a.aggregate, agg, ROOT)
        print(json.dumps({'cases': agg['cases'], 'episodes': sum(p['episodes'] for p in agg['profiles'].values()),
                          'fingerprint': fingerprint}, sort_keys=True))
        return 0
    except (ur.TracingNotOff, ur.UnsafePath, uc.SpecError, ValueError, OSError, KeyError) as exc:
        print('error: ' + type(exc).__name__ + ': ' + str(exc)[:100], file=sys.stderr)
        return 2
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
