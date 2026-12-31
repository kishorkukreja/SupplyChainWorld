"""Write docs/harness-pilot-1-plan.md from the committed pilot plan, so the document always quotes the plan's current hash.

    PYTHONPATH=src python scripts/harness_pilot_doc.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / 'evidence' / 'harness-bare-check' / 'plan_pilot_1.json'
DOC = ROOT / 'docs' / 'harness-pilot-1-plan.md'

TEXT = """# Stage 4 pilot: manager, plan and skills against Pi bare (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not start the run: that needs the owner's go file for this plan's hash and the launch checks. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `{hash}` (the hash of `evidence/harness-bare-check/plan_pilot_1.json`; the launch check compares them)

## Question

Does the manager, the plan or the skills change what a model does on S01, compared with Pi bare? And is a change from the manager's cadence, or from our own wording and hints? Design and limits: `docs/harness-stage4.md`. A pilot, not a benchmark: it says nothing about model ability.

## What runs

Five arms, same world, checker and fixtures: `bare`, `mgr_neutral` (the control list: same cadence, generic wording, no skills), `mgr_s01`, `mgr_s01_plan`, `mgr_s01_skills`. Committed comparisons: neutral against bare, S01 against neutral, plan and skills each against S01.

{models}

{n} steps in all, one at a time, each model probed first with the bare arm. A model whose probe fails is excluded with no substitute.

## What it costs (an ESTIMATE, PROVISIONAL)

About INR {inr} on Sarvam (glm5.3-flash), nothing on OpenRouter. The estimate takes the measured bare cost per episode of run 3ed5391d2b8b and multiplies managed arms by an ASSUMED factor of {factor}. The run has no money limit of its own; the INR 10000 total across all runs holds, and the run pauses after the first Sarvam model if it costs more than 1.5 times its estimate.

## Reporting

Per arm and model: completed episodes, invalid actions, mean net cost, unit-days late, OTIF orders met, and the paired difference for each committed comparison. No verdict and no test: two to six cells per arm cannot support one.
"""


def main():
    plan = json.loads(PLAN.read_text())
    models = '\n'.join('- %s (%s): %d fixtures, %d repeat(s), %d episodes' % (m['label'], m['provider'], len(plan['cells'][m['id']]['fixtures']),
                                                                           plan['cells'][m['id']]['repeats'], plan['estimate']['per_model'][m['id']]['episodes'])
                       for m in plan['models'])
    DOC.write_text(TEXT.format(hash=plan['plan_sha256'], models=models, n=plan['queue_length'], inr=plan['estimate']['expected_sarvam_inr'],
                               factor=plan['estimate']['cost_factor_managed']))


if __name__ == '__main__':
    sys.exit(main())
