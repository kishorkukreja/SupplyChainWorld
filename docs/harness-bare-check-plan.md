# Pi bare check: plan (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not authorize the run: that needs the owner's separate go, a re-read price table and the launch checks below. All business numbers are PROVISIONAL, needs practitioner value. Review so far is owner review only, not independent. Nothing here says anything about model ability, generalization or training value.

plan_sha256: `20e96a595d51a061fca0cc7e1733c1097f8759343b1d725609ce571dbd019ea6` (the hash of `evidence/harness-bare-check/plan.json`; the launch check compares them)

## What the run is for

Pi bare is the new baseline arm. Before any other arm is compared with it, check that Pi bare, on the same world, checker, fixtures and models, behaves close enough to the eval19-5 loop (v0.7) to serve as that baseline. This is a screen for breakage and large differences. It cannot show that the two are equal.

Differences are expected by design and are not bugs: Pi keeps the whole conversation (no rolling window of 8 exchanges), the tool names carry the prefix `mcp__world__`, and Pi adds a model line and a working-directory line to the prompt. The world, the checker, the five fixtures and the six models are the same.

## What is run

- Models, in eval19-5's order with Ernie replaced: sarvam-105b, Intellect 4 (free, `prime-intellect/intellect-4:free`), glm5.3-flash, Nemotron 3 Ultra (free), deepseekv4.1-flash-1017, Flint v1.0 (free). Ernie 5.5 flash preview was dropped on 2026-12-30: its free slug is no longer on OpenRouter's public model list (only the paid one is), so it cannot run at USD 0; in the stopped run every one of its requests got HTTP 404 "unavailable for free", which also explains why it took no action. Intellect 4 free is listed with price 0 and supports tools; it has no eval19-5 results, so it is run and checked (probe, integrity) but never compared with the old harness. Its calls and tokens in the estimate are borrowed from the other free models (an estimate; it is free).
- Fixtures: the five S01 v0.7 fixtures. Repeats: 2. That is 60 episodes, 30 on Sarvam, of which 50 (five models) are compared with eval19-5.
- One episode at a time. For each model: one probe episode, then its 10 episodes (repeat 1 over the five fixtures, then repeat 2). The queue has 66 steps (`plan.json`, `queue`).
- Per-episode request cap: 6 per day of the horizon (30 for 5 days, 60 for 10), as in eval19-5. The shim enforces it; a reply cut at the output cap is retried at a larger cap (4096, then 8192) and each retry counts.
- Every model call goes through the model shim, so the free-only OpenRouter rule and the INR 10000 total across all runs hold. Pi's own process gets no key variable.

## The probe (first step of each model)

One 5-day episode (`s07-sudden-5d`, repeat 0, not one of the 10) through the whole path. A single request would not show that tool results flow back and the model continues. It passes when all of these hold (`probe_verdict`):

1. The world accepted at least 3 actions (a real multi-turn episode).
2. The checker finds it feasible and replays it; no leak flag.
3. The shim refused no request; the provider was not stopped; at most 1 cut reply.
4. For a Sarvam model, a call was priced from reported usage.

A model that fails is excluded from the full set and reported. Nobody is substituted. Its probe cost is still counted.

**A provider rate limit is not a failure (issue #129).** If the shim's breaker stops a model after 6 consecutive HTTP 429 answers and the model made no accepted action, the probe verdict is `not_tested`, not `retry_translated` or `exclude`, and the probe record says `provider_limited: true`. The driver then waits 5, 15 and 30 minutes, probing again after each wait. A model that is still limited after the last wait is set aside as `not_tested` (nobody is substituted) and the result lists it under `not_tested`, apart from the models that failed. The same label applies to a model whose episodes are all lost to 429s. A limit never hides a leak or a harness error. The first live run (run `3ed5391d2b8b`) set `prime-intellect/intellect-4:free` aside because every request got 429; that was a limit, so its tool calling was not tested.

**The free-model translator.** The shim can read a text reply that is exactly `{"tool": name, "arguments": {...}}` as a tool call, and it only acts when the reply has no native tool call. It is unit and fuzz tested, and the dry run passes a whole episode through Pi with text replies. It has not met a real model. It also has a gap: nothing tells a text-only model to answer in that shape, because Pi bare's prompt is the v0.7 prompt and lists no tools in text. So it can only help a model that already writes that shape unprompted. The rule: an OpenRouter model whose probe has no accepted action and no translation gets one more probe with translation on, free of charge; if that fails too it is excluded. Adding a format instruction would change the prompt, which is a new arm, so it is not done here. All six models returned native tool calls in eval19-5 through the same request shape, so the expected outcome is that no model needs the translator. The probe records native or translated for each model.

## Stop conditions (fixed in advance)

- The first scored episode the checker finds infeasible, not replayable or leaking stops the whole run (a harness or checker problem, not a result).
- More than 3 episodes lost to the harness (Pi error, no world record, shim fault) make the verdict invalid.
- Per model, the breaker as in eval19-5: 6 consecutive 429 or 2 consecutive 403 without a 200. A stop older than a stated number of hours may be lifted on resume, and only the episodes lost to it are rerun.
- Per provider, 1500 requests for the whole run, retries included.
- After the first Sarvam model finishes its probe and 10 episodes, spend above 1.5 times its estimate pauses the run for the owner.
- **No limit of the run's own (owner, 2026-12-30: the INR 200 limit is removed).** Sarvam spend is bounded by the INR 10000 total across all runs: the run's allowance is what was left of it when the plan was made, and the ledger refuses to pass INR 10000 whatever a plan says. The other brakes stay: one Sarvam episode never spends more than INR 10, the run pauses if the first Sarvam model costs more than 1.5 times its estimate, and OpenRouter models cost USD 0. Each episode starts its own shim, whose cap is the smaller of INR 10000 and (spend so far + the allowance it is given), so a `RunBudget` shared by all episodes gives each episode only what is left of the run allowance (the allowance minus what the ledger says the run has spent, and never more than INR 10), and no Sarvam episode starts when nothing is left or when its worst-case requests would pass the run's 1500-request cap. A Sarvam episode cannot be run without that budget, and only the six models of this plan can run. (An earlier version of this plan gave each episode the whole allowance: a reviewer found it, and a test now runs three episodes in a row against one small allowance.)
- The checkpoint (`checkpoint_ok`) pauses the run after the first Sarvam model if its spend is above 1.5 times its estimate. The driver that calls it is not written yet: the function and the budget are, and tested.

## Spend

| | Probe | 10 episodes | 
|---|---|---|
| sarvam-105b | 1.3 | 21.2 |
| glm5.3-flash | 1.6 | 23.9 |
| deepseekv4.1-flash-1017 | 2.0 | 26.0 |

Expected Sarvam spend about **INR 76** for probes plus episodes (INR, GST included, PROVISIONAL). eval19-5 spent INR 69.8 on its 60 episodes. OpenRouter free models cost USD 0. There is **no limit of its own** for the run (the owner removed the INR 200 limit on 2026-12-30): it is bounded only by what is left of the INR 10000 total, INR 9832.96 when this plan was made (INR 167.04 recorded). The expected spend is about 1 percent of that, so the first Sarvam model's checkpoint at 1.5 times its estimate is the brake that would catch a run costing far more than expected. If every probe also needed a repeat, the extra cost is under INR 5.

How it was worked out. Measured: the size of every request through real Pi and the real shim, step by step (mocked dry run), and eval19-5's calls, completion tokens and first-call prompt tokens for each model and fixture. Estimated: the bytes-per-token ratio (Pi's first request against eval19-5's first-call tokens, so within a few percent), and that Pi bare makes the same number of calls as the eval19-5 loop for the same model and fixture. Projected Pi prompt tokens come out between 0.97 and 1.07 times eval19-5's per model, because the observations after the first are small. The price table reproduces eval19-5's recorded cost (INR 2.19 per episode for sarvam-105b against 2.19 recorded). Not known: whether Pi bare really makes the same number of calls. This run is what finds out, and the checkpoint above catches a large miss early.

## The mocked dry run (done, committed)

30 episodes (6 model setups by 5 fixtures): real Pi 1.12.0, the real shim, the real S01 v0.7 world and the independent checker, with a scripted policy as the model. All 30 completed, feasible, replayed, no leak, no stop. The first request is 30.6 to 31.5 KB and each later request grows by about 0.9 KB. The mock does not tell how a real model behaves, so call counts and token counts of a real model come from eval19-5. The dry run uses a throwaway copy of the ledger, never the committed one.

## The rule that decides if Pi bare matches eval19-5 (fixed before any result)

Run on the models that passed the probe, both sides restricted to them. `decide` returns one of:

- **invalid**: a scored Pi episode is infeasible, not replayable, leaks, or accepted a zero or negative quantity; or more than 3 episodes were lost to the harness. A harness or checker problem, never a result about Pi bare.
- **incomplete**: fewer than 24 comparable (model, fixture) cells.
- **flagged**: a screen below has p < 0.10. Look for the cause in the records before Pi bare is used as the baseline.
- **consistent**: no screen crossed. This means "no difference detected at this sample size", never "equal".

Screens: completed episodes (one-sided exact Fisher, Pi worse); and, over (model, fixture) cells, the paired relative difference of invalid actions, net cost, unit days late and on-time orders (two-sided sign-flip test, exact up to 16 non-zero cells, then a resample with seed 20261229). The scale of each difference is the reference's own mean size of that metric on that fixture, fixed from eval19-5 alone. Metrics are never combined. Episodes lost to a provider (429 and the like) are rerun as in eval19-5 and not compared.

## How small a difference 2 repeats can detect

50 episodes against 50, 25 cells (Intellect 4 has no reference). Measured on eval19-5's own noise:

| Screen | Smallest true shift reliably found (80 percent) |
|---|---|
| completed episodes | a drop of about 14 points (98 to 84 percent) |
| net cost | about 28 percent of the fixture's mean cost |
| unit days late | about 40 percent |
| invalid actions | about 0.26 of the fixture's mean |
| on-time orders | about 0.10 orders per cell |

These are floors: they leave out real differences between the loops for particular models or fixtures. One model or one fixture has 2 episodes per side and nothing can be said about it. The false-alarm rate was measured by splitting eval19-5 into two halves of the same loop: **18.5 percent** of 200 splits were flagged. So `flagged` is a reason to look, not a failure, and a clean verdict does not prove the loops are equal.

## What must be true at launch

`PYTHONPATH=src python scripts/harness_bare_launch_check.py` checks, and the run does not start unless all hold:

1. This plan is committed and unchanged (the file hash equals the hash above).
2. The price table was re-read from docs.sarvam.ai and confirmed: `evidence/harness-bare-check/price_table_confirmation.json` names the current table hash and is at most 3 days old.
3. The committed ledger opens, starts with origin/main's lines (local lines not yet pushed also pass; the cap stays safe), has no stop events and no uncommitted change; the allowance equals INR 10000 minus the ledger total the plan recorded, the ledger never fell below that recorded total, and some of the INR 10000 is left. A test ledger never passes.
4. `SARVAM_API_KEY` and `OPENROUTER_API_KEY` are present, checked by name only, never printed. In this container the OpenRouter key is injected by the proxy rather than set as a variable; the owner states that with `SCW_OPENROUTER_VIA_PROXY=1`, and it has not been tested.
5. One run at a time: no other process holds the ledger lock, and `owner_go.json` names the owner's go message and this plan's hash. The go file must not be tracked by git (it is git-ignored), so that a pull request or a merge cannot supply it; it is put on the running machine by hand after the owner's go. The check cannot prove who wrote the file, only that it names this plan and did not arrive in a commit. The check is a snapshot and the lock is not held between the check and the run. The plan also records the hashes of the rule code, its two input files and the Sarvam price table, and the launch check recomputes them, so changing any of them after the plan was committed stops the run until a new plan is committed (the live transport file joins that list in its own PR). After the run the ledger is committed and pushed before anything else is started.
6. The installed Pi equals the pinned 1.12.0.

## Not done here

- The live transports (the real HTTP calls to the two providers) are not built into the episode driver's caller; the driver takes them as arguments, as the dry run does with mocks. Building and testing them is the first step after the owner's go, and no live call is made before that.
- Whether Sarvam accepts the request shape Pi sends through the shim is unchecked until the probe.
- The translator against any real model.
- Training-use terms of every provider.

## Traceability

| Requirement | Evidence |
|---|---|
| Queue: each (model, fixture, repeat) once, probe first, stable | `test_harness_bare_check.Queue` (property) |
| Probe rule | `ProbeRule` (property, fuzz) |
| Rule is deterministic, order independent, integrity first, and stricter evidence never turns flagged into consistent | `DecideProperties` (property) |
| Malformed rows or summaries are rejected cleanly | `DecideFuzz` |
| Statistics are exact where claimed | `Statistics` |
| Allowance never above the remaining total | `Allowance` (property) |
| Launch checks refuse on any missing fact and never print a key | `LaunchChecks`, `LaunchScript` |
| Plan file equals what the code builds; doc hash equals plan hash | `PlanFiles` |
| Dry run committed matches a rerun | `DryRunEndToEnd` |
| Pi, shim, world, checker end to end; per-episode cap; translation path | `DryRunEndToEnd` (real Pi) |
| Module imports no world, runner, checker or adapter | `Independence` |

## Review findings fixed before this plan went to the owner

A fresh read-only reviewer tried to break the rules, the allowance maths and the launch check. Fixed, each with a test:
- The allowance was per episode, not per run (high). Now a shared `RunBudget` (above).
- A leak or non-positive quantity in a row set aside as lost, or in an unscored row, was ignored (medium). Integrity is now judged on every Pi row. More than 25 percent of Pi episodes lost to the provider gives no verdict (rerun first). Rows are checked against the queue: no duplicates, repeats 1 and 2 only, every row states its zero-quantity count (a missing count is not zero).
- A probe that errored or did not reach the end of its horizon could pass (medium). It cannot now.
- The plan hash covered only plan.json (medium). It now also binds the rule code, inputs and price table (above).
- The allowance check did not recompute the rule, accepted negative numbers and booleans, and `allowance_for` had no ceiling (medium). Fixed.
- `run_episode` accepted any model (low). Only the plan's six models run.
Known and left as is: the owner-go file cannot prove who wrote it (above); setting `SCW_OPENROUTER_VIA_PROXY=1` marks the OpenRouter key as present without checking it (the cost is bounded because only `:free` ids pass the adapter); the five screens have no multiplicity correction and treat episodes as independent (the false-alarm rate above is measured on the reference); the launch check's lock probe briefly takes and releases the ledger lock file (git-ignored).

## Second review pass (a different fresh reviewer, on this PR and the transports PR together)

Fixed, each with a test:
- (Both findings below were about the INR 200 limit, which the owner removed on 2026-12-30; the crash-and-restart point still holds for the recorded start.)
- **The run allowance did not survive a crash or restart (medium-high).** `RunBudget`'s start was only in memory, so a restarted driver got a fresh INR 200 and forgave what a killed run had already reserved. The plan now records `spend.ledger_total_at_plan_inr` (the committed ledger's total when the plan was made), and a real run builds its budget with `RunBudget.from_plan(plan)`: the run may spend until the committed ledger holds that figure plus the allowance, whatever the driver remembers. Spend by anyone else between the plan and the run counts against the allowance too (conservative). The launch check fails once none is left, or if the ledger holds less than the plan recorded.
- **The INR 200 was only a number in the plan (medium).** A plan edited to a bigger expected spend, with its hash recomputed, passed. `MAX_RUN_ALLOWANCE_INR = 200` is now a constant in code, hashed into the plan, and the launch check and the plan builder refuse more. Raising it needs a code change that the owner sees in the hash.
- **"Committed" meant "no change against local HEAD" (medium).** `skip-worktree` or an unpushed local commit passed. The plan on disk must now equal `origin/main`'s plan byte for byte, checked before launch and before every request.
- **Files that enforce the money and key rules were not bound (medium).** The plan now also hashes `sarvam_adapter`, `llm_adapter`, `eval19` (the request guard), `harness_pi_runner` (strips keys from Pi's environment), `harness_config` and `harness_mcp`, as well as the files listed before.

Answered and left as stated limits (no code can fix these here):
- **Durability.** The ledger is appended to before each request is sent (the reserve line), so a killed process leaves its worst-case reservation on disk and the restarted run counts it. It is on the local disk only until committed and pushed. If the container is lost before the push, those lines are gone and the committed ledger understates the spend. The plan requires the driver to commit and push the ledger after every Sarvam episode, which bounds that loss to one episode (under the remaining allowance); it is not prevented. Two containers with separate checkouts can each spend against the same remaining total until one pushes: the lock is per checkout.
- The 1500-request run cap counts logical completions, not HTTP retries, so it can be passed by retries. The INR cap and the per-episode cap still bound the spend, so it is a defence in depth only.
- `run_episode` and the shim accept any callable as a transport, and the frozen older scripts make real calls with no go check. This plan's gate protects the transports built here; it cannot stop code that uses another transport. The Sarvam ledger still binds any Sarvam call through the shim; OpenRouter on the old paths has no gate beyond free-only.
- The environment's proxy and CA settings are honoured, as the container needs them: a proxy that terminates TLS with a trusted CA would see the Authorization header. In this sandbox the proxy injects the OpenRouter key.
- The go file's author cannot be proven (above). No driver script exists yet; `checkpoint_ok`, the breaker and the integrity stop are functions that the driver must call, and no code in this repository calls them. The driver is written after the owner's go on this plan.
