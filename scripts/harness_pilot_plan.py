"""Build the stage 4 pilot plan (issue #60): the arms, the queue, the cost estimate and the hashes of every file the arms use.

    PYTHONPATH=src python scripts/harness_pilot_plan.py --write evidence/harness-bare-check/plan_pilot_1.json

The plan is a pre-registration: commit it on its own, before any model call. Merging it does not start a run. It makes no model call and reads no key."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_pilot_episode as pe  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_pilot as hp  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
# what the arms add to the bare-check bound files: the manager code, the episode runner, the pilot rules and driver, every decision list and skill
PILOT_FILES = ('src/supplychainworld/harness_manager.py', 'src/supplychainworld/harness_pilot.py', 'scripts/harness_pilot_episode.py',
               'scripts/harness_pilot_run.py', 'scripts/harness_pilot_plan.py', 'src/supplychainworld/harness_context.py', 'src/supplychainworld/world_mcp_v7.py',
               'harness/pi/manager/decisions_s01.json', 'harness/pi/manager/decisions_s01_neutral.json',
               *sorted(str(p.relative_to(ROOT)) for p in (ROOT / 'harness' / 'pi' / 'manager' / 'skills').glob('*.md')))


def sha(rel):
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def build(ledger_total=None):
    return hp.build_plan(pilot_bound={f: sha(f) for f in PILOT_FILES}, ledger_total_at_plan_inr=sat.committed_total_spent() if ledger_total is None else ledger_total,
                         rule_files_sha256={f: sha(f) for f in gate.BOUND_FILES}, price_table_sha256=sat.price_table_hash(),
                         reference_sha256=sha('evidence/harness-bare-check/eval19_5_reference.json'), dry_run_sha256=sha('evidence/harness-bare-check/dry_run.json'),
                         configs={a: pe.arm_config_hash(a) for a in hp.ARMS})


def pilot_bound_ok(plan):
    """True when every pilot file still hashes to what the plan recorded (the launch script checks this beside the bare-check gate)."""
    try:
        files = plan['bound']['pilot_files_sha256']
        return set(files) == set(PILOT_FILES) and all(sha(f) == h for f, h in files.items())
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
    print('plan_sha256', plan['plan_sha256'], 'queue', plan['queue_length'], 'expected Sarvam INR', plan['estimate']['expected_sarvam_inr'])
    for m, e in plan['estimate']['per_model'].items():
        print(' ', m, e)


if __name__ == '__main__':
    main()
