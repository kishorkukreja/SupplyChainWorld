"""Build the final S01 benchmark plan (issue #150): the queue, the cost estimate and the hashes of every file the two profiles use.

    PYTHONPATH=src python scripts/harness_benchmark_plan.py --write evidence/harness-bare-check/plan_s01_benchmark_1.json

The plan is a pre-registration: commit it on its own, LAST (after the scenario, the profiles and the container are settled), before any model call.
Merging it does not start a run: a run needs the owner's go for this exact plan hash. It makes no model call and reads no key.

The smallest OTIF difference worth acting on is the owner's choice (card of 2026-12-31 15:23: "20 more per 100 runs"), recorded here as DELTA_OTIF."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_benchmark_episode as bee  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import world_mcp_v9 as w9  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
DELTA_OTIF = 0.20       # the owner's choice: 20 more orders met per 100 runs (2026-12-31 15:23 UTC, decision card). PROVISIONAL until a practitioner confirms.
WORLD_NAME, PROBE = 'S01 v0.9 supplier delay', 's09-sudden-5d'


def bench_files():
    """Every file the two profiles and the driver use. Globs, so a part added later (the advisor, the what-if tools) is bound the moment it exists."""
    out = set()
    for pat in ('src/supplychainworld/harness_*.py', 'src/supplychainworld/world_mcp_*v9*.py', 'src/supplychainworld/world_mcp_hooked*.py',
                'src/supplychainworld/world_mcp_checked.py', 'src/supplychainworld/world_mcp_shaped.py', 'src/supplychainworld/dynamic_v9.py',
                'src/supplychainworld/dynamic_verifier_v9.py', 'src/supplychainworld/agent_runner_v9.py', 'src/supplychainworld/episode_grade.py',
                'scripts/harness_benchmark_*.py', 'fixtures/dynamic/v0.9/*.json', 'harness/pi/bare/*', 'harness/pi/manager/*.json', 'harness/pi/manager/skills/*.md'):
        out.update(str(p.relative_to(ROOT)) for p in ROOT.glob(pat) if p.is_file())
    return sorted(out - set(gate.BOUND_FILES))


def sha(rel):
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def world():
    fx = w9.load_fixtures_v9()
    return {'name': WORLD_NAME, 'fixtures': [f['fixture_id'] for f in fx], 'probe_fixture': PROBE, 'horizon_days': {f['fixture_id']: f['horizon_days'] for f in fx}}


def build(ledger_total=None, models=hb.MODELS):
    return hb.build_plan(world=world(), delta_otif=DELTA_OTIF, ledger_total_at_plan_inr=sat.committed_total_spent() if ledger_total is None else ledger_total,
                         rule_files_sha256={f: sha(f) for f in gate.BOUND_FILES}, price_table_sha256=sat.price_table_hash(),
                         bench_files_sha256={f: sha(f) for f in bench_files()}, configs={p: bee.profile_config_hash(p, 'v0.9') for p in hb.PROFILE_ORDER},
                         extra_inputs={'eval19_5_reference_sha256': sha('evidence/harness-bare-check/eval19_5_reference.json'),
                                       'dry_run_sha256': sha('evidence/harness-bare-check/dry_run.json'),
                                       'delta_otif_source': 'owner decision card, 2026-12-31 15:23 UTC: 20 more per 100 runs'}, models=models)


def bench_bound_ok(plan):
    """True when every benchmark file still hashes to what the plan recorded and no file of the glob is missing or new."""
    try:
        files = plan['bound']['benchmark_files_sha256']
        return set(files) == set(bench_files()) and all(sha(f) == h for f, h in files.items())
    except (KeyError, TypeError, OSError):
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write')
    a = ap.parse_args()
    plan = build()
    text = json.dumps(plan, indent=1, sort_keys=True) + '\n'
    if a.write:
        Path(a.write).write_text(text)
    print('plan_sha256', plan['plan_sha256'], 'queue', plan['queue_length'], 'expected Sarvam INR', plan['estimate']['expected_sarvam_inr'], 'range', plan['estimate']['range_sarvam_inr'])
    for m, e in plan['estimate']['per_model'].items():
        print(' ', m, e)


if __name__ == '__main__':
    main()
