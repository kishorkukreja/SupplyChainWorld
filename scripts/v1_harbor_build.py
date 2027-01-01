#!/usr/bin/env python3
"""Build a Harbor task that runs the v1 manager and stock Pi in the sealed container (spec docs/harness-next-version-spec.md 10.3).

It does not edit the old builder. It asks `harbor_pi_build.build_task` for the plain v0.9 world (profile pi_bare_v9: the world server with no hooks and no
advisor tool, so the model has nothing but the propose-only server), then lays the v1 agent side over it: the v1 modules and their imports (none holds world or
checker code; a test checks), the in-container script, and a profile.json that names the v1 profile, the request cap and the adviser model. The task's agent
command is switched to the v1 script. New versions beside old ones: nothing the old builder writes is changed except those three files."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harbor_pi_build as build  # noqa: E402

ROOT = build.ROOT
V1_TEMPLATE = ROOT / 'harbor_tasks' / 'pi-s01-v1'
ENTRY = 'v1_container'
WORLD_PROFILE = 'pi_bare_v9'          # the plain world: no hooks, no advisor tool, no domain tools
OLD_COMMAND = 'run_pi_episode.py'
NEW_COMMAND = 'run_v1_episode.py'


def _wider_cases(task, fixture):
    """A replacement case is not in the v0.9 file the old world server reads: serve it with the v9x server (same server, wider lookup) and ship its fixture file."""
    from supplychainworld import v1_cases as vcases
    if fixture['fixture_id'] not in vcases.extra_ids():
        return
    world = task / 'environment' / 'world'
    for mod in sorted(set(build.closure('v1_world_server')) | {'v1_cases'}):
        if not (world / 'src' / 'supplychainworld' / (mod + '.py')).exists():
            build._copy(build.SRC / (mod + '.py'), world / 'src' / 'supplychainworld' / (mod + '.py'))
    build._copy(ROOT / vcases.EXTRA_FILE, world / vcases.EXTRA_FILE)
    opts = json.loads((world / 'options.json').read_text())
    opts['server_args'] = ['-m', 'supplychainworld.v1_world_server'] + opts['server_args'][2:]
    (world / 'options.json').write_text(json.dumps(opts, indent=1) + '\n')


def build_v1_task(fixture, out, profile, advisor_model=None, with_pi_modules=True):
    sys.path.insert(0, str(ROOT / 'src'))
    from supplychainworld import v1_episode as ep
    from supplychainworld import v1_play as vp
    basic = profile == WORLD_PROFILE          # the basic arm: the old agent side unchanged, only the case lookup is wider
    if not basic and profile not in vp.PROFILES:
        raise ValueError('unknown v1 profile %r (one of %s)' % (profile, ', '.join(sorted(vp.PROFILES))))
    if not basic and vp.PROFILES[profile]['advisor'] and not advisor_model:
        raise ValueError('the profile %s needs an adviser model' % profile)
    if advisor_model and (basic or not vp.PROFILES[profile]['advisor']):
        raise ValueError('the profile %s takes no adviser' % profile)
    task = build.build_task('v09', fixture, out, with_pi_modules, WORLD_PROFILE, None)
    _wider_cases(task, fixture)
    if basic:
        return task
    agent = task / 'environment' / 'agent'
    for mod in sorted(build.lazy_imports(set(build.closure(ENTRY)))):
        build._copy(build.SRC / (mod + '.py'), agent / 'src' / 'supplychainworld' / (mod + '.py'))
    build._copy(V1_TEMPLATE / 'run_v1_episode.py', agent / 'run_v1_episode.py')
    prof = json.loads((agent / 'profile.json').read_text())
    prof.update(profile=profile, harness='v1', max_requests=ep.request_cap(fixture['fixture_id']), advisor_model=advisor_model)
    (agent / 'profile.json').write_text(json.dumps(prof, indent=1) + '\n')
    shim = task / 'pi_harness_agent.py'
    text = shim.read_text()
    if text.count(OLD_COMMAND) != 1:
        raise RuntimeError('the agent shim no longer names %s exactly once; the v1 switch needs a look' % OLD_COMMAND)
    shim.write_text(text.replace(OLD_COMMAND, NEW_COMMAND))
    return task


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--profile', required=True)
    ap.add_argument('--advisor-model')
    ap.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    from supplychainworld import v1_cases as vcases
    sys.path.insert(0, str(ROOT / 'src'))
    fixture = vcases.fixture_by_id(a.fixture)
    print(build_v1_task(fixture, a.out, a.profile, a.advisor_model))


if __name__ == '__main__':
    main()
