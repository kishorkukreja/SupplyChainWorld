# Pi bare check, follow-up 1: the two models the first run did not test (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not authorize the run: that needs the owner's separate go for this plan's hash and the launch checks below. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `293b55e616646ceb77b92a26fcdc48c7a31b4769d9f579dac225dd97700cc1cf` (the hash of `evidence/harness-bare-check/plan_followup_1.json`; the launch check compares them)

## Why

The first run (`3ed5391d2b8b`, plan `1f797458…dd08`) finished with the verdict `incomplete` (20 comparable cells, 24 needed) because two free models were never tested:

- `prime-intellect/intellect-4:free`: every request got HTTP 429 (a provider rate limit). Its tool calling was not tested.
- `recursive/flint-v1.0:free`: every request got HTTP 404; the free slug is gone from the public model list. Not tested.

This follow-up runs `prime-intellect/intellect-4:free` and `recursive/flint-v1.1:free` (the exact id, not the `~recursive/flint-latest:free` alias) through the same Pi bare path, the same world, checker and fixtures.

## What it is, and what it is not

- 2 models, 2 probes and 20 episodes (22 steps), one at a time, all on OpenRouter free models: **no Sarvam spend**. The ledger is only checked, not spent against.
- **A first look at two new models, not a comparison.** Neither has eval19-5 rows (Flint v1.0 did; v1.1 is a different model), so nothing here is compared with the old harness. `decide` reports `not_compared` with each model's episodes and completed count, integrity (feasible, replay, leaks, non-positive quantities) is judged on every row, and the verdict is `incomplete` by construction.
- **It cannot change the first run's verdict.** It adds no comparable cells, so the first run stays `incomplete`, and the 24-cell rule is not lowered.
- Each model is probed first. A rate-limited probe waits 5, 15 and 30 minutes and is probed again; a model still limited after that is `not_tested`, not failed.

## What must be true at launch (in addition to the first plan's checks)

1. Every OpenRouter model of the plan is on OpenRouter's public model list right now, at price 0. The launch check reads the public list (one GET, no key, no model call). A model that is missing, priced, or a list that cannot be read refuses the launch. The first run would have been stopped before it started by this check for Flint v1.0.
2. The run is started with `SCW_BARE_PLAN=plan_followup_1.json`; only the plans listed in the gate can be named. The go file names this plan's hash, so the first plan's go cannot start it.
3. No Sarvam key is needed because no Sarvam model is in the plan; the OpenRouter key is still checked by name.

## Not done here

- No go has been given and none is assumed. The go card must state the Flint swap (v1.0 to v1.1) so the owner can object.
- Whether Flint v1.1 behaves like v1.0 is unknown; a probe is how this is found out.
