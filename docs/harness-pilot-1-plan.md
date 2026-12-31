# Stage 4 pilot: manager, plan and skills against Pi bare (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not start the run: that needs the owner's go file for this plan's hash and the launch checks. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `1ddb01069761c99a4aa8a18f499d540fdf90fd83ba478685eb39e58429a8e59f` (the hash of `evidence/harness-bare-check/plan_pilot_1.json`; the launch check compares them)

## Question

Does the manager, the plan or the skills change what a model does on S01, compared with Pi bare? And is a change from the manager's cadence, or from our own wording and hints? Design and limits: `docs/harness-stage4.md`. A pilot, not a benchmark: it says nothing about model ability.

## What runs

Five arms, same world, checker and fixtures: `bare`, `mgr_neutral` (the control list: same cadence, generic wording, no skills), `mgr_s01`, `mgr_s01_plan`, `mgr_s01_skills`. Committed comparisons: neutral against bare, S01 against neutral, plan and skills each against S01.

- GLM 5.3 flash (sarvam): 2 fixtures, 1 repeat(s), 10 episodes
- Nemotron 3 Ultra (openrouter): 3 fixtures, 2 repeat(s), 30 episodes

42 steps in all, one at a time, each model probed first with the bare arm. A model whose probe fails is excluded with no substitute.

## What it costs (an ESTIMATE, PROVISIONAL)

About INR 77.57 on Sarvam (glm5.3-flash), nothing on OpenRouter. The estimate takes the measured bare cost per episode of run 3ed5391d2b8b and multiplies managed arms by an ASSUMED factor of 3.5. The run has no money limit of its own; the INR 10000 total across all runs holds, and the run pauses after the first Sarvam model if it costs more than 1.5 times its estimate.

## Reporting

Per arm and model: completed episodes, invalid actions, mean net cost, unit-days late, OTIF orders met, and the paired difference for each committed comparison. No verdict and no test: two to six cells per arm cannot support one.
