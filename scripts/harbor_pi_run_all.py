"""Run stock Pi in Harbor on every S01 case, one after another, and print one table (new file).

    python scripts/harbor_pi_run_all.py --world-version v07 --out /tmp/harbor-all [--harbor /path/to/harbor] [--standin play|idle]

Builds the tasks (`harbor_pi_build`), runs each with the scripted STAND-IN model behind the real shim (no live model, no cost), reads
each trial's verifier reward and the agent's probe, and writes `summary.json` and `summary.md` in `--out`. A case whose trial did
not produce a verdict is listed as such, never skipped. One live run at a time: this script runs the cases strictly in sequence.
Exit code 0 only when every case has a verdict.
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
sys.path.insert(0, str(ROOT / 'scripts'))
import harbor_docker_up as dockerup  # noqa: E402
import harbor_pi_build as build  # noqa: E402

METRICS = ('net_cost', 'service_penalties', 'on_time_units', 'delivered_total', 'otif_orders_met')


def collect(jobs_dir, name):
    """The newest trial folder of task `name` under `jobs_dir`: its reward, verdict and probe (None when missing)."""
    trials = sorted(Path(jobs_dir).glob('*/%s__*' % name), key=lambda p: p.stat().st_mtime)
    if not trials:
        return None
    trial = trials[-1]

    def load(rel):
        path = trial / rel
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return None
    return {'reward': load('verifier/reward.json'), 'verdict': load('verifier/verdict.json'), 'probe': load('agent/probe.json'),
            'accounting': load('agent/shim_accounting.json')}


def row(fixture_id, got):
    r = (got or {}).get('reward')
    probe = (got or {}).get('probe') or {}
    acc = ((got or {}).get('accounting') or {}).get('openrouter') or {}
    sealed = bool(probe) and 'READABLE' not in (probe.get('paths') or {}).values() and probe.get('outside_network') not in (None, 'REACHABLE')
    return {'fixture_id': fixture_id, 'verdict': r is not None, 'reward': (r or {}).get('reward'), 'completed': (r or {}).get('completed'),
            'violations': (r or {}).get('violations'), **{m: (r or {}).get(m) for m in METRICS}, 'sealed': sealed,
            'model_requests': acc.get('requests'), 'refused_by_shim': acc.get('refused')}


def table(rows):
    cols = ['fixture_id', 'reward', 'completed', 'violations', *METRICS, 'sealed', 'model_requests', 'refused_by_shim']
    lines = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    for r in rows:
        lines.append('| ' + ' | '.join('no verdict' if (c == 'reward' and not r['verdict']) else str(r[c]) for c in cols) + ' |')
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--world-version', default='v07', choices=sorted(build.WORLD_VERSIONS))
    ap.add_argument('--out', default=None)
    ap.add_argument('--harbor', default=os.environ.get('SCW_HARBOR_BIN') or shutil.which('harbor'))
    ap.add_argument('--standin', default='play', choices=('play', 'idle', 'cover', 'slow'))
    ap.add_argument('--fixture', action='append')
    ap.add_argument('--profile', default=None, help='harness profile (default: the standard one)')
    ap.add_argument('--advisor-model', default=None, help='replace the profile\'s advisor model (the rehearsal uses one the stand-in Sarvam table knows)')
    a = ap.parse_args(argv)
    if not a.harbor:
        print('harbor command not found (pass --harbor or set SCW_HARBOR_BIN)', file=sys.stderr)
        return 2
    out = Path(a.out or tempfile.mkdtemp(prefix='scw-harbor-all-'))
    sock = out / 'sock'
    sock.mkdir(parents=True, exist_ok=True)
    sock.chmod(0o777)
    rows = []
    for fixture in build.fixtures(a.world_version):
        if a.fixture and fixture['fixture_id'] not in a.fixture:
            continue
        dockerup.ensure_docker()
        task = build.build_task(a.world_version, fixture, out / 'tasks', True, a.profile, a.advisor_model)
        env = dict(os.environ, SCW_STANDIN=a.standin, SCW_REPO_ROOT=str(ROOT), SCW_SOCKET_DIR=str(sock),
                   PYTHONPATH=os.pathsep.join([str(task), str(ROOT / 'src')]))
        subprocess.run([a.harbor, 'run', '-p', str(task), '--agent', 'pi_harness_agent:PiHarnessAgent', '-o', str(out / 'jobs')],
                       env=env, capture_output=True, text=True, timeout=1800)
        rows.append(row(fixture['fixture_id'], collect(out / 'jobs', task.name)))
    (out / 'summary.json').write_text(json.dumps({'world_version': a.world_version, 'standin': a.standin, 'rows': rows}, indent=1))
    (out / 'summary.md').write_text(table(rows) + '\n')
    print(table(rows))
    return 0 if rows and all(r['verdict'] for r in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
