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
CHECK_SOURCE = TEMPLATE / 'tests' / 'check.py'       # the checker entry point; picks the v0.7 or v0.9 checker by the record's own schema

WORLD_VERSIONS = {
    'v07': {
        'session': ('world_mcp_v7', 'WorldSession'),     # builds the first observation the agent is shown (same code the world server runs)
        'verifier_entry': 'dynamic_verifier_v7',
        'fixture_file': 'fixtures/dynamic/v0.7/scenarios.json',
        'profiles': ('full_v1', 'pi_bare'),              # the first is the default
    },
    'v09': {
        'session': ('world_mcp_v9', 'WorldSessionV9'),
        'verifier_entry': 'dynamic_verifier_v9',
        'fixture_file': 'fixtures/dynamic/v0.9/scenarios.json',
        'profiles': ('full_v3_v9', 'full_v4_v9', 'full_v2_v9', 'full_v2_stuck_v9', 'full_v1_v9', 'pi_bare_v9'),    # the first that exists is the default
    },
}
AGENT_ENTRY = 'harness_managed_episode'       # the agent side of an episode; its import closure holds no world code (a test checks)
MAX_DECISIONS_PER_DAY = 12
PI_MAX_TOKENS = 16384                        # what Pi may ask for per reply; equals harness_managed_episode.OUTPUT_TOKENS (a test pins it)


def lazy_imports(mods):
    """Package modules that `mods` import INSIDE a function (the import scan in a child process never runs those functions), followed
    transitively. Found by reading the source, so a new lazy import in a harness module is picked up without an edit here."""
    import ast
    found, todo = set(mods), list(mods)
    while todo:
        tree = ast.parse((SRC / (todo.pop() + '.py')).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None:
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
                names = [node.module]
            else:
                continue
            for n in names:
                if (SRC / (n + '.py')).exists() and n not in found:
                    found.add(n)
                    todo.append(n)
    return found


def case_alias(fixture_id):
    """An opaque name for a case, for the agent side: the case names (sudden, warned-delayed, ...) describe the scenario."""
    return 'case-' + hashlib.sha256(fixture_id.encode()).hexdigest()[:8]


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


def build_task(version, fixture, out, with_pi_modules=True, profile=None, advisor_model=None):
    sys.path.insert(0, str(ROOT / 'src'))
    from supplychainworld import harness_profiles as hprof
    cfg = WORLD_VERSIONS[version]
    known = [p for p in cfg['profiles'] if p in hprof.names()]      # a profile this checkout does not have yet is not offered
    profile = profile or known[0]
    if profile not in known:
        if profile in hprof.names():
            raise ValueError('profile %s does not belong to world version %s (use one of %s)' % (profile, version, ', '.join(known)))
        raise hprof.UnknownProfile('no profile named %r' % (profile,))
    server_args = hprof.world_server_args(profile, fixture['fixture_id'], '/opt/scw/out', *( (advisor_model,) if advisor_model else () ))
    server_module = server_args[1].split('.', 1)[1]
    alias = case_alias(fixture['fixture_id'])
    agent_server_args = [alias if a == fixture['fixture_id'] else a for a in server_args]     # the agent folder never holds the case name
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
    for mod in closure(server_module):
        _copy(SRC / (mod + '.py'), world / 'src' / 'supplychainworld' / (mod + '.py'))
    _copy(SRC / '__init__.py', world / 'src' / 'supplychainworld' / '__init__.py')
    for f in (ROOT / 'harness' / 'pi' / 'bare').glob('*'):
        _copy(f, world / 'harness' / 'pi' / 'bare' / f.name)
    _copy(ROOT / cfg['fixture_file'], world / cfg['fixture_file'])
    for extra in ('fixtures/dynamic/v0.7/scenarios.json',):       # a later world version imports the earlier worlds, which read their own fixtures
        if cfg['fixture_file'] != extra:
            _copy(ROOT / extra, world / extra)
    advisor_on = '--advisor' in server_args and server_args[server_args.index('--advisor') + 1] != 'off'
    (world / 'options.json').write_text(json.dumps({'fixture_id': fixture['fixture_id'], 'profile': profile, 'server_args': server_args,
                                                    'advisor': advisor_on}, indent=1) + '\n')
    # agent (readable by the agent user)
    agent = task / 'environment' / 'agent'
    for mod in sorted(lazy_imports(set(closure(AGENT_ENTRY)))):
        _copy(SRC / (mod + '.py'), agent / 'src' / 'supplychainworld' / (mod + '.py'))
    _copy(SRC / '__init__.py', agent / 'src' / 'supplychainworld' / '__init__.py')
    for f in ('package.json', 'package-lock.json'):
        _copy(ROOT / 'harness' / 'pi' / f, agent / 'harness' / 'pi' / f)
    for f in (ROOT / 'harness' / 'pi' / 'bare').glob('*'):
        _copy(f, agent / 'harness' / 'pi' / 'bare' / f.name)
    shutil.copytree(ROOT / 'harness' / 'pi' / 'manager', agent / 'harness' / 'pi' / 'manager')
    import importlib
    module, cls = cfg['session']
    session = getattr(importlib.import_module('supplychainworld.' + module), cls)(fixture)
    observation = session.initial_observation()
    (agent / 'first_prompt.txt').write_text('The plant is open. First observation:\n' + json.dumps(observation))
    (agent / 'builder_view.json').write_text(json.dumps(observation))
    (agent / 'profile.json').write_text(json.dumps({'profile': profile, 'fixture_id': alias, 'server_args': agent_server_args,
                                                     'max_decisions': MAX_DECISIONS_PER_DAY * fixture['horizon_days'],
                                                     'max_tokens': PI_MAX_TOKENS}, indent=1) + '\n')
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
    (task / 'task.toml').write_text(TASK_TOML.format(fixture_id=fixture['fixture_id'], version=version, profile=profile))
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
profile = "{profile}"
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
timeout_sec = 1500.0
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
    ap.add_argument('--profile', default=None, help='harness profile (default: the standard one for the world version)')
    ap.add_argument('--advisor-model', default=None, help='replace the profile\'s advisor model (a setting of the run plan)')
    ap.add_argument('--out', default=None)
    ap.add_argument('--skip-pi-modules', action='store_true', help='structure only (no 170 MB of Pi packages); the image will not run')
    a = ap.parse_args(argv)
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix='scw-pi-tasks-'))
    chosen = [f for f in fixtures(a.world_version) if not a.fixture or f['fixture_id'] in a.fixture]
    if not chosen:
        print('no such fixture', file=sys.stderr)
        return 2
    for f in chosen:
        print(build_task(a.world_version, f, out, not a.skip_pi_modules, a.profile, a.advisor_model))
    return 0


if __name__ == '__main__':
    sys.exit(main())
