"""Generate the Pi-in-Harbor tasks (one per S01 fixture) from the template in `harbor_tasks/pi-s01/` and the repository sources.

New file; nothing existing is edited. The world and checker version is a SETTING (`--world-version`, a row in WORLD_VERSIONS), so a
later world version is a new row, not a rewrite. Output goes to `--out` (default: a new folder under the system temp directory);
generated tasks are not committed, they are rebuilt from sources every time, so a copy can never be stale.

What each task folder holds (see docs/harbor-pi.md):
* environment/agent/   what the agent user may read: harness modules (config, MCP rule, Pi runner), pinned Pi (package.json and lockfile),
                       the Pi bare prompt and tool lists, the two relays, the driver. No world code, no scenario.
* environment/world/   what only root may read: simulator and runner modules, the hidden fixtures, the world daemon.
* tests/               the separate verifier: independent checker modules, the one hidden fixture, check.py.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'harbor_tasks' / 'pi-s01'
SRC = ROOT / 'src' / 'supplychainworld'
CHECK_SOURCE = ROOT / 'harbor_tasks' / 's01-v07-warned-delayed' / 'tests' / 'check.py'

WORLD_VERSIONS = {
    'v07': {
        'world_entry': 'world_mcp_checked',
        'verifier_entry': 'dynamic_verifier_v7',
        'fixture_file': 'fixtures/dynamic/v0.7/scenarios.json',
        'tool_set': None,        # None = the harness default (Pi bare), so the world serves the tool list the Pi config hash describes
    },
}
AGENT_MODULES = ['harness_config', 'harness_mcp', 'harness_pi_runner']


def closure(entry):
    """The package modules imported by `entry` (found by importing it in a clean child process)."""
    import subprocess
    code = ("import sys; before=set(sys.modules); import supplychainworld.%s; "
            "print('\\n'.join(sorted(m.split('.',1)[1] for m in set(sys.modules)-before if m.startswith('supplychainworld.'))))" % entry)
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True, env={'PYTHONPATH': str(ROOT / 'src'), 'PATH': ''})
    return sorted(set(out.stdout.split()) | {entry})


def _link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst, follow_symlinks=False)


def _copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def pi_modules():
    """Pi's packages for the lockfile, installed once into a cache folder with `npm ci --ignore-scripts` (no install scripts run)."""
    lock = ROOT / 'harness' / 'pi'
    digest = hashlib.sha256((lock / 'package-lock.json').read_bytes() + (lock / 'package.json').read_bytes()).hexdigest()[:16]
    cache = Path(os.environ.get('SCW_PI_CACHE') or Path(tempfile.gettempdir()) / 'scw-pi-cache') / digest
    if not (cache / 'node_modules' / '.bin' / 'pi').exists():
        cache.mkdir(parents=True, exist_ok=True)
        for f in ('package.json', 'package-lock.json'):
            shutil.copyfile(lock / f, cache / f)
        subprocess.run(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], cwd=cache, check=True, capture_output=True)
    return cache / 'node_modules'


def fixtures(version):
    return json.loads((ROOT / WORLD_VERSIONS[version]['fixture_file']).read_text())['fixtures']


def build_task(version, fixture, out, with_pi_modules=True):
    cfg = WORLD_VERSIONS[version]
    task = Path(out) / ('pi-' + fixture['fixture_id'])
    if task.exists():
        shutil.rmtree(task)
    # template files
    for rel in ('environment/Dockerfile', 'environment/docker-compose.yaml', 'tests/Dockerfile', 'tests/test.sh'):
        _copy(TEMPLATE / rel, task / rel)
    _copy(CHECK_SOURCE, task / 'tests' / 'check.py')
    _copy(TEMPLATE / 'pi_harness_agent.py', task / 'pi_harness_agent.py')
    # world (root only)
    world = task / 'environment' / 'world'
    for name in ('entrypoint.sh', 'world_daemon.py'):
        _copy(TEMPLATE / 'world_overlay' / name, world / name)
    for mod in closure(cfg['world_entry']):
        _copy(SRC / (mod + '.py'), world / 'src' / 'supplychainworld' / (mod + '.py'))
    _copy(SRC / '__init__.py', world / 'src' / 'supplychainworld' / '__init__.py')
    for f in (ROOT / 'harness' / 'pi' / 'bare').glob('*'):
        _copy(f, world / 'harness' / 'pi' / 'bare' / f.name)
    _copy(ROOT / cfg['fixture_file'], world / cfg['fixture_file'])
    sys.path.insert(0, str(ROOT / 'src'))
    from supplychainworld import harness_config as hc
    tool_set = cfg['tool_set'] or hc.validate_switches(None)['tool_set']
    (world / 'options.json').write_text(json.dumps({'fixture_id': fixture['fixture_id'], 'tool_set': tool_set,
                                                    'hooks_before': False, 'retries': 1, 'domain_tools': False}, indent=1) + '\n')
    # agent (readable by the agent user)
    agent = task / 'environment' / 'agent'
    for mod in AGENT_MODULES:
        _copy(SRC / (mod + '.py'), agent / 'src' / 'supplychainworld' / (mod + '.py'))
    _copy(SRC / '__init__.py', agent / 'src' / 'supplychainworld' / '__init__.py')
    for f in ('package.json', 'package-lock.json'):
        _copy(ROOT / 'harness' / 'pi' / f, agent / 'harness' / 'pi' / f)
    for f in (ROOT / 'harness' / 'pi' / 'bare').glob('*'):
        _copy(f, agent / 'harness' / 'pi' / 'bare' / f.name)
    for f in (TEMPLATE / 'agent_overlay').glob('*.*'):
        if f.is_file() and f.suffix in ('.py', '.sh'):
            _copy(f, agent / f.name)
    if with_pi_modules:
        shutil.copytree(pi_modules(), agent / 'harness' / 'pi' / 'node_modules', symlinks=True, copy_function=_link_or_copy)
    # verifier (separate container): independent checker modules only
    verifier_modules = [m for m in closure(cfg['verifier_entry']) if m.startswith('dynamic_verifier')]
    (task / 'tests' / 'scw_verifier').mkdir(parents=True, exist_ok=True)
    (task / 'tests' / 'scw_verifier' / '__init__.py').write_text('')
    for mod in verifier_modules:
        _copy(SRC / (mod + '.py'), task / 'tests' / 'scw_verifier' / (mod + '.py'))
    (task / 'tests' / 'fixture.json').write_text(json.dumps(fixture, indent=1, sort_keys=True) + '\n')
    (task / 'task.toml').write_text(TASK_TOML.format(fixture_id=fixture['fixture_id'], version=version))
    (task / 'instruction.md').write_text(INSTRUCTION)
    return task


TASK_TOML = '''schema_version = "1.4"

[task]
name = "scw/pi-s01-{fixture_id}"
version = "0.1.0"
description = "Stock Pi playing S01 ({version}), fixture {fixture_id}, inside a sealed container. All numbers PROVISIONAL, needs practitioner value."
authors = []
keywords = ["supply-chain", "synthetic", "provisional", "pi"]

[metadata]
scenario = "S01"
world_version = "{version}"
fixture_id = "{fixture_id}"
review = "none (owner review only, not independent)"

[verifier]
timeout_sec = 120.0
environment_mode = "separate"
network_mode = "no-network"

# After the agent phase, as root: copy the world's own record out of the root-only folder for the separate verifier.
[[verifier.collect]]
command = "mkdir -p /logs/artifacts/world && cp /opt/scw/out/*.json* /logs/artifacts/world/"
user = "root"

[agent]
timeout_sec = 900.0
user = "agent"
network_mode = "no-network"

[environment]
network_mode = "no-network"
build_timeout_sec = 900.0
os = "linux"
'''

INSTRUCTION = '''You run the supply side of a small plant, working through the tools Pi gives you. The harness hands the first
observation to Pi; you decide what to buy, produce and when to advance the day. All numbers are synthetic and provisional.
'''


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--world-version', default='v07', choices=sorted(WORLD_VERSIONS))
    ap.add_argument('--fixture', action='append', help='fixture id (default: every fixture of the version)')
    ap.add_argument('--out', default=None)
    ap.add_argument('--skip-pi-modules', action='store_true', help='structure only (no 170 MB of Pi packages); the image will not run')
    a = ap.parse_args(argv)
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix='scw-pi-tasks-'))
    chosen = [f for f in fixtures(a.world_version) if not a.fixture or f['fixture_id'] in a.fixture]
    if not chosen:
        print('no such fixture', file=sys.stderr)
        return 2
    for f in chosen:
        print(build_task(a.world_version, f, out, not a.skip_pi_modules))
    return 0


if __name__ == '__main__':
    sys.exit(main())
