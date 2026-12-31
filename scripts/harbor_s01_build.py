"""Sync the copied files of the Harbor S01 trial task from the repository (new file, nothing existing is edited).

A Harbor task is a self-contained folder, so the world modules, the independent checker modules and the one fixture are
COPIES. This script makes the copies and `--check` fails when they differ from the sources, so a stale task cannot pass.

* environment/world/supplychainworld/: only the simulator and runner modules the v0.7 world needs (found by importing them).
* tests/scw_verifier/: only dynamic_verifier_v4..v7 (they import no simulator code; the repository AST test enforces it).
* environment/scenario.json and tests/fixture.json: the one S01 v0.7 fixture. The first is for the world container, the
  second for the separate verifier. Neither is ever shown to the agent.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / 'harbor_tasks' / 's01-v07-warned-delayed'
FIXTURE_FILE = ROOT / 'fixtures' / 'dynamic' / 'v0.7' / 'scenarios.json'
FIXTURE_ID = 's07-warned-delayed-10d'
VERIFIER_MODULES = ['dynamic_verifier_v4', 'dynamic_verifier_v5', 'dynamic_verifier_v6', 'dynamic_verifier_v7']
PKG = ROOT / 'src' / 'supplychainworld'


def world_modules():
    sys.path.insert(0, str(ROOT / 'src'))
    before = set(sys.modules)
    import supplychainworld.agent_runner_v7  # noqa: F401
    import supplychainworld.dynamic_v7  # noqa: F401
    names = sorted(m.split('.', 1)[1] for m in set(sys.modules) - before if m.startswith('supplychainworld.'))
    return sorted(set(names) | {'agent_runner_v7', 'dynamic_v7'})


def expected_files():
    files = {}
    for name in world_modules():
        files[TASK / 'environment' / 'world' / 'supplychainworld' / (name + '.py')] = (PKG / (name + '.py')).read_text()
    files[TASK / 'environment' / 'world' / 'supplychainworld' / '__init__.py'] = (PKG / '__init__.py').read_text()
    files[TASK / 'tests' / 'scw_verifier' / '__init__.py'] = ''
    for name in VERIFIER_MODULES:
        files[TASK / 'tests' / 'scw_verifier' / (name + '.py')] = (PKG / (name + '.py')).read_text()
    fixture = next(f for f in json.loads(FIXTURE_FILE.read_text())['fixtures'] if f['fixture_id'] == FIXTURE_ID)
    text = json.dumps(fixture, indent=1, sort_keys=True) + '\n'
    files[TASK / 'environment' / 'scenario.json'] = text
    files[TASK / 'tests' / 'fixture.json'] = text
    return files


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true', help='fail if any copy differs from its source')
    args = ap.parse_args(argv)
    bad = []
    for path, text in expected_files().items():
        if args.check:
            if not path.exists() or path.read_text() != text:
                bad.append(str(path.relative_to(ROOT)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    if bad:
        print('out of date:', *bad, sep='\n  ')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
