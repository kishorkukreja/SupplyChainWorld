#!/usr/bin/env python3
"""Build or verify a held-out S01 validation set in a private store OUTSIDE the repository.

  build:  SEED_VAR=... python scripts/build_unseen_cases.py build  --spec PRIVATE_SPEC.json --seed-env SEED_VAR --out PRIVATE_DIR
  verify: SEED_VAR=... python scripts/build_unseen_cases.py verify --seed-env SEED_VAR --out PRIVATE_DIR
  seed-only (no spec to pass on): SEED_VAR=... python scripts/build_unseen_cases.py build --spec-from-seed --seed-env SEED_VAR --out PRIVATE_DIR
  demo:   SEED_VAR=... python scripts/build_unseen_cases.py build  --demo --seed-env SEED_VAR --out /tmp/throwaway

The seed is read from an environment variable, never from the command line. Only counts, a winnable count and the
keyed set fingerprint are printed; no case, answer or spec content is ever printed or logged. The spec file and the
output directory must be outside the repository. No model is called and nothing is sent anywhere.
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]

from supplychainworld import unseen_cases_v9 as u  # noqa: E402
from supplychainworld.lineage import PrivateStore  # noqa: E402


def _seed(name):
    value = os.environ.get(name)
    if not value:
        raise u.SpecError(f'environment variable {name} is not set')
    return value


def _outside_repo(path):
    resolved = Path(path).resolve()
    if resolved == ROOT or ROOT in resolved.parents:
        raise u.SpecError('spec and output must be outside the repository')
    return resolved


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', choices=('build', 'verify'))
    ap.add_argument('--spec')
    ap.add_argument('--spec-from-seed', action='store_true', help='draw the spec from the seed (nobody has to see a spec)')
    ap.add_argument('--demo', action='store_true', help='use the throwaway demo spec (test material only)')
    ap.add_argument('--seed-env', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args(argv)
    try:
        out = _outside_repo(args.out)
        seed = _seed(args.seed_env)
        store = PrivateStore(out, ROOT)
        if args.command == 'verify':
            print(json.dumps(u.verify_private(store, seed), sort_keys=True))
            return 0
        if [args.demo, bool(args.spec), args.spec_from_seed].count(True) != 1:
            raise u.SpecError('give exactly one of --spec, --demo and --spec-from-seed')
        if args.spec_from_seed:
            spec = u.random_spec(seed)
        elif args.demo:
            from support.unseen_demo_spec import demo_spec
            spec = demo_spec()
        else:
            spec = json.loads(Path(_outside_repo(args.spec)).read_text())
        fixtures = []
        for rel in ('v0.9/scenarios.json', 'v0.9-replacement/cases.json'):
            fixtures += json.loads((ROOT / 'fixtures/dynamic' / rel).read_text())['fixtures']
        sigs = u.public_signatures(fixtures)
        cases, answers, stats = u.build_set(spec, seed, public_sigs=sigs)
        u.write_private(store, cases, answers, spec)
        print(json.dumps(u.public_report(cases, answers, seed, stats), sort_keys=True))
        return 0
    except (u.SpecError, ValueError, OSError, KeyError) as exc:
        print('error: ' + type(exc).__name__ + ': ' + str(exc)[:120], file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
