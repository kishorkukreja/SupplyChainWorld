# eval19-5 test plan: six models on S01 v0.7 (prepared, not run)

Status: PRE-REGISTRATION TEXT. Code, roster and tests only. No model has been called. This file is hashed by `evidence/eval19-5/plan.json`, which is committed on its own before any call. A plan committed after a call is not a pre-registration. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review only, not independent. Nothing here is a claim about model ability, generalization or training value. This run tests the scenario, not the models.

## Why this run exists

The six-model stress test on S01 v0.6 (`docs/eval19-3-findings/SUMMARY.md`, 2026-11-28) found problems in what the scenario shows and tells the model, and in how the harness reports. They were fixed in new versions beside the old ones (PR #53, PR #54). The owner wants one rerun to see whether those fixes did what they were built to do. Gemma 4 31B returned only upstream 429 in that run (0 episodes, no data), so it is replaced by `recursive/flint-v1.0:free` (OpenRouter free, verified by the owner to return tool calls at $0 pricing).

## What is run

6 models x 5 S01 v0.7 scenarios x 2 repeats = **60 episodes** (30 on OpenRouter free models, 30 on Sarvam). Each model plays its 10 episodes (repeat 1 over the five scenarios, then repeat 2) before the next model starts. Sequential, one episode at a time.

| Order | Model | Route | Rule |
|---|---|---|---|
| 1 | `sarvam-105b` | Sarvam (`sarvam_adapter`) | paid, shared INR cap |
| 2 | `baidu/ernie-5.5-flash-preview:free` | OpenRouter (`llm_adapter`) | free only, USD 0 |
| 3 | `glm5.3-flash` | Sarvam | paid, shared INR cap |
| 4 | `nvidia/nemotron-3-ultra-550b-a55b:free` | OpenRouter | free only, USD 0 |
| 5 | `deepseekv4.1-flash-1017` | Sarvam | paid, shared INR cap |
| 6 | `recursive/flint-v1.0:free` | OpenRouter | free only, USD 0 |

Scenarios, in order: `s07-sudden-5d`, `s07-warned-delayed-10d`, `s07-warned-no-delay-10d`, `s07-multitier-cancel-10d`, `s07-alt-cheaper-10d` (the v0.7 fixtures, same horizons and numbers as v0.6; all numbers PROVISIONAL).

## What changed for the model, compared with eval19-3

1. **Length-aware adapter** (`llm_adapter_v2`). A reply cut at the output cap with no text and no tool call gets its own nudge ("cut off, reply with a short single tool call"), a doubled `max_tokens` (4096 then 8192, never above the 8192 ceiling), its own budget of 2 in a row, and then the stop reason `truncated`. A tool call resets the cap to 4096.
2. **Final-day text.** The rules, the `read_scorecard` and `advance_day` descriptions and the refusal text say: on the final day call `advance_day` to finish; the scorecard is available after that.
3. **Lateness-cost line.** Once an alert is visible, each observation that changed carries the USD cost of one more day of undelivered units per open order and the order's penalty cap. Arithmetic on visible terms only.
4. **Non-positive quantities are refused** by the world ("quantity must be above zero"). The tool schema offers no quantity below 1. To produce nothing, call `advance_day`.
5. **Changes-only observations.** The first message is the complete view; later messages carry only what changed. The system prompt explains how to read a change. The harness keeps the complete view (`ViewTracker`), so `read_state` returns it, and when the rolling window of 8 exchanges drops old messages the first message is replaced by the complete view as of the oldest kept exchange, so the kept changes always apply to it.
6. **Unparsable tool arguments** (cut or invalid JSON, not an object) are sent to the runner as `{"unparsed_arguments": text}`. The runner refuses them and changes nothing. The model is told its arguments were not a valid JSON object. This exists because the independent checker would otherwise grade a correctly refused call as a malformed record (see the gaps below).

Prompt, tools and limits are frozen at the commit that carries the plan. They are not tuned to individual failures.

## Money and request rules (stated before any call)

- **OpenRouter: USD 0 ceiling.** Only ids ending in `:free`. `llm_adapter.AdapterConfig` refuses any other id, the length-aware agent re-checks the config, and the roster, the plan check and the run all refuse a paid id. Tested.
- **Sarvam: hard cap INR 10000 for the whole run**, across all three Sarvam models, one ledger (`sarvam_spend.jsonl`), through `sarvam_adapter` only. Prices come from the pinned table in `sarvam_adapter` (PROVISIONAL, read 2026-11-23, to be re-read before the run). Every call reserves its worst case before it is sent. The reservation is computed from the request's own `max_tokens`, so a raised cap is reserved at the raised price, and a call that does not fit the remaining cap is refused and never sent. Unknown billing (timeout, 5xx, unreadable 200, crash) is counted at the worst case, never at zero. The run stops when a call could pass the cap. For scale only: if every one of the 1620 Sarvam calls were reserved at 8192 output tokens and an assumed 60000 request bytes, the reservations would sum to about INR 2086 (an illustration; calls settle at priced usage, which is far smaller; eval19-3 spent about INR 86 on its Sarvam models).
- **Request caps:** 2000 HTTP requests per route (OpenRouter, Sarvam), retries included, shared by all models of the route and kept across restarts. The worst case of model calls is 1620 per route (6 x horizon days per episode, nudges included).
- **Throttle:** at least 3.5 seconds between requests on a route. A full run takes hours.
- **Breaker:** a model is stopped after 6 consecutive HTTP 429 or 2 consecutive HTTP 403 with no 200 between. The stop is stored with its UTC time and the counts (`stopped_v5.json`). A resume may lift a stop older than a stated number of hours (`--lift-stops-after-hours`); then the episodes recorded as not run because of the stop, and episodes in which the agent never acted because every call was refused or limited by the provider (429 or another provider error), are MOVED to `lifted/` (kept) and run again. Nothing else is rerun.
- **Credentials:** `SARVAM_API_KEY` and, if set, `OPENROUTER_API_KEY`, read only from the environment, never printed, logged, stored or committed. Tested: no key in any state file or stdout.
- **Tracing:** Langfuse, off unless `SCW_LANGFUSE=1` and the keys are set. Each finished episode is exported once with the tag `model:<id>` and the trace name `run-s01-episode-<id>` (`tracing_v2`). A tracing failure never costs a run. The private run files are the record of truth.

## Grading

Every episode is graded by the independent v0.7 checker (`dynamic_verifier_v7.verify_run`) on the recorded history, the claimed scorecard, the action log AND every observation the model was shown; replayed on a fresh world (`replay_v7`); and scanned for leaks over everything the model saw (system prompt, tool schemas, every message, `read_state` results). A pass flag from the simulator is never read. The verifier stays independent of the simulator code. Metrics are reported separately and never combined into one score. Net cost is never shown without on-time orders, penalties, cancelled value and unit days late. USD (OpenRouter) and INR (Sarvam) are never mixed. A run is SCORED only if it completed, has a scorecard and at least one accepted action.

## What counts as a pass for the SCENARIO changes

The comparison is with eval19-3 on the five models that ran in both (sarvam-105b, Ernie, glm5.3-flash, Nemotron, deepseekv4.1-flash-1017: 50 episodes). Flint has no run 3 baseline and is reported on its own. The run 3 numbers come from `docs/eval19-3-findings/` and are repeated in the plan file. A comparison is made only when all 50 of those episodes ran; before that the summary says `incomplete` and shows the counts so far.

| Count | Run 3 | Rule (this run, same 50 episodes) |
|---|---|---|
| C1 completed episodes | 40 of 50 | more than 40 is improved, 40 unchanged, fewer worse |
| C2 episodes lost to the output cap (no action, stopped by cut replies) | 10 | fewer than 10 improved, 10 unchanged, more worse. `truncated` stops are counted and shown separately |
| C3 episodes with a refused `read_scorecard` on the final day | 12 (sarvam 7, Nemotron 5) | fewer than 12 improved, 12 unchanged, more worse |
| C4 split decisions: (model, fixture) pairs with both repeats complete whose accepted recovery actions differ | at least 4, counted by hand | REPORTED only, no threshold. A lower count is consistent with the lateness line helping; it is not proof |
| C5 zero or negative quantity | accepted by the v0.6 world | accepted must be exactly 0 on every episode (hard rule, checked by the independent checker); refused attempts are counted and shown |
| Integrity gate | all verified in run 3 | every scored episode feasible on the checker, replay-reproduced and without an observation leak. If not, the result is a harness or checker problem, not a scenario result |

A pass on C1 to C3 means the scenario changes did what they were built to do on these counts. It does not mean a model is good or bad, and it is not evidence of training value. A result of `unchanged` or `worse` is reported as it is, with the cause looked for in the records.

## Not checked before the run

- Whether Sarvam accepts the tool-call request shape and a `max_tokens` of 8192, and returns token usage. The `check` subcommand tests this with one small call per model (a few paise), in a session that has the key.
- Whether a larger cap fixes the cuts at 4096 tokens. A model that spends the whole cap on hidden reasoning can be cut again; that ends as `truncated` and counts as lost to the cap.
- Whether reasoning tokens are included in `completion_tokens` on the Sarvam models.
- OpenRouter free-model daily request limits.
- Whether models read changes-only observations correctly. This is one of the things the run looks at.
- Training-use terms of every provider. Nothing here supports training use.

## Known gaps, disclosed before the run

- **Checker label for a run with nothing recorded.** `dynamic_verifier_v7` reports a run with no recorded attempt as `observation_malformed` and a refused call with non-mapping arguments as `malformed_event`. Neither is a violation by the model. The harness avoids the second (point 6 above) and the summary never scores the first. The checker is not edited (it is hashed); whether to change it is for the owner.
- **Trace view of a long episode.** `tracing.py` rebuilds "what the model saw" from the recorded observations without the window rebase, so for steps past the 8-exchange window the Langfuse input is the changes, not the rebased first message. The private run files and the manifest are exact.
- **Prompt size.** The first message is the complete view (about 10 KB of JSON with the rules). It is resent at the head of every request. Requests are still much smaller than in run 3 once the game is past the first days, but the total token saving was not measured here.
- **No practitioner review** of any business number or of the rule texts.

## How the run goes

1. `PYTHONPATH=src python scripts/run_eval19_v5.py plan` writes `evidence/eval19-5/plan.json` (no model call). It is committed alone.
2. `check --state DIR --live` (a session that has the keys): one small call per model asking for the raised cap.
3. `run --state DIR --live [--model ID]`: refuses unless the plan is committed, clean, and every hashed file still matches. `run` without `--model` plays the whole queue in order. `run --model ID` plays one model and shares the ledgers in DIR, so the INR cap stays one cap. Restart-safe: counters are rebuilt from the ledgers.
4. `summary --state DIR` prints the general table and the C1 to C5 counts.

## Files that touch model calls or spend (for review)

| File | What it does |
|---|---|
| `src/supplychainworld/llm_adapter.py` | OpenRouter request, `:free` rule (frozen, not edited) |
| `src/supplychainworld/llm_adapter_v2.py` | length-aware call step, raised `max_tokens`, `truncated` (not edited by this work) |
| `src/supplychainworld/sarvam_adapter.py` | Sarvam transport, price table, INR reservation and cap (frozen, not edited) |
| `src/supplychainworld/eval19.py` | `Guard`: request caps, breaker, throttle, private-marker scan (frozen, not edited) |
| `src/supplychainworld/eval19_v5.py` | builds the prompt, tools and agent, runs one episode, grades it (new) |
| `src/supplychainworld/eval19_v5_run.py` | queue, plan, run loop, ledgers, breaker with time, live check (new) |
| `scripts/run_eval19_v5.py` | the command line and its refusals (new) |
| `config/eval19_v5_roster.json` | the six models and their route (new) |
| `src/supplychainworld/tracing_v2.py` | Langfuse export with the model tag (new; sends data to Langfuse only when enabled) |

## Test traceability (software only)

| Requirement | Tests |
|---|---|
| A model that reads only the request rebuilds the true view at every step, any window | `test_eval19_v5.PropertyViews` |
| Nothing hidden is sent; every rule sentence is stated; the prompt explains changes | `test_eval19_v5.PropertyViews`, `PromptText` |
| A cut reply recovers or stops as `truncated`; every cap sent is between base and ceiling | `test_eval19_v5.PropertyCuts`, `E2E`; `test_eval19_v5_run_e2e.CutModel` |
| Hostile or broken model replies and damaged observations never crash or accept a zero quantity | `test_eval19_v5.FuzzModel`, `FuzzObservations` |
| Every episode of the 60-episode plan completes, verifies on the v0.7 checker, replays and is leak free (mocked transports) | `test_eval19_v5_run_e2e.FullRun` |
| Models run one after another, Sarvam and OpenRouter alternating | `test_eval19_v5_run_property.Queue`, `test_eval19_v5_run_e2e.FullRun` |
| Sarvam cap and request caps never exceeded, also across restarts; one cap for the whole run | `ResumeAfterAStop`, `SharedLedger`, fuzz `HostileProviders` |
| OpenRouter paid ids refused; Sarvam ids outside the table refused | property `Roster`, fuzz `MalformedInputs`, `test_eval19_v5.E2E` |
| Plan check refuses an edited, removed or unlisted frozen file; every imported module is hashed | fuzz `MalformedInputs`, property `PlanIntegrity`, `HashCompleteness` |
| Breaker stops exactly by the frozen rule and stores a time; stops can be lifted and episodes rerun | property `BreakerTime`, e2e `StopAndLift` |
| No key in any state file or output | e2e `FullRun`, `ScriptEntry`, fuzz `HostileProviders` |
| Script refuses without `--live`, without a committed plan, with a missing key | e2e `ScriptEntry` |
| Tracing carries the model tag and name, is never raising, adds nothing else | `test_tracing_v2` |
| Summary counts scored runs properly, keeps USD and INR apart, applies C1 to C5 | `test_eval19_v5_summary`, property `SummaryRules`, e2e `FullRun` |

Browser tests are not needed: no page or report changed.

## Review status

Implemented and tested by software only. Not run with any model. Reviewed by the owner only. Merge risk of the PR that carries this: see the PR description (it touches sensitive areas: adapters that make model calls and spend rules).
