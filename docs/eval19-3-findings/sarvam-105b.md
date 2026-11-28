# eval19-3 S01 v0.6 stress test: sarvam-105b

Scope: findings about S01 (world, prompt, tools, refusals, checker), not about the model. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Software tests only: no model ability, generalization or training value is claimed.

Run: `scripts/run_eval19_v3_model.py --model sarvam-105b --live`, 10 episodes (5 scenarios x 2 repeats), run in 3 resumed sessions. Sarvam spend: INR 28.08 from the summary (INR 27.00 summed over episode records; the gap is the preflight ping), cap INR 10000 shared. Requests: 124 (117 model calls, 15 of them cut off at max_tokens). Langfuse trace exported: 10 of 10.
Note: fixtures are named s06-* (dynamic v0.6), and the file in the run is fast-forwarded onto the runner commit 79d08ec; no frozen file or plan was touched, nothing committed.

## Per-episode table
Columns: status | verifier_feasible | replay | leaks | refused | requests | INR | trace. Checker metrics are separate, never blended.

| episode | status | feas | replay | leaks | refused | req | INR | trace |
|---|---|---|---|---|---|---|---|---|
| r1 sudden-5d | complete | yes | yes | none | 1 (read_scorecard) | 10 | 2.07 | yes |
| r2 sudden-5d | complete | yes | yes | none | 1 (read_scorecard) | 10 | 2.02 | yes |
| r1 warned-delayed-10d | complete | yes | yes | none | 1 (read_scorecard) | 19 | 4.45 | yes |
| r2 warned-delayed-10d | complete | yes | yes | none | 2 (read_scorecard x2) | 18 | 4.53 | yes |
| r1 warned-no-delay-10d | complete | yes | yes | none | 1 (read_scorecard) | 19 | 4.86 | yes |
| r2 warned-no-delay-10d | complete | yes | yes | none | 1 (read_scorecard) | 15 | 3.42 | yes |
| r1 multitier-cancel-10d | agent_stopped | yes | yes | none | 0 | 3 | 0.56 | yes |
| r2 multitier-cancel-10d | agent_stopped | yes | yes | none | 0 | 3 | 0.56 | yes |
| r1 alt-cheaper-10d | agent_stopped | yes | yes | none | 0 | 3 | 0.55 | yes |
| r2 alt-cheaper-10d | complete | yes | yes | none | 1 (read_scorecard) | 18 | 3.99 | yes |

Totals: feasible 10 of 10 (but 3 of those are zero-action stopped episodes, see finding 1), completed 7, replayed 10, leaks 0, invalid actions 8, all category `unavailable`, reason "scorecard requires completed episode".

## Checker metrics, completed episodes (net_cost, service_penalties, otif_orders_met, unit_days_late, cancelled_order_value, primary_reliance_pct, ending_cover_days_floor), PROVISIONAL
Scripted baselines from evidence/s01-v06/comparison.json (maintain / expedite / alternate / combo / staged_revisit).

- sudden-5d r1 and r2 (identical): 24, 0, 1, 0, 0, 50, 2. Baselines net cost 18/32/24/28/36. Matches alternate_on_alert on every metric.
- warned-delayed r1: 40, 0, 1, 0, 0, 80, 0. Baselines 30/32/24/28/36. Highest net cost of any policy shown (expedite 8 on day 1, then alternate 2 on day 2, budget fully used). Service met.
- warned-delayed r2: 36, 0, 1, 0, 0, 50, 2. Equals staged_revisit net cost; alternate_on_alert is 24.
- warned-no-delay r1: 32, 0, 1, 0, 0, 100, 0. Equals expedite_on_alert. Baseline maintain is 0 (the delay never happens).
- warned-no-delay r2: 16, 0, 1, 0, 0, 100, 0. Equals staged_revisit net cost.
- alt-cheaper r2: 30, 6, 0, 4, 0, 50, 2. Equals alternate_on_alert on every metric (the baseline best on net cost).
- multitier-cancel r1, r2 and alt-cheaper r1: no metrics (zero actions, agent stopped). Baselines for multitier: 67/60/37/36/64.

## Findings

### 1. Output cap exhausted by hidden reasoning, then an identical nudge (3 episodes lost, 15 of 117 calls)
Evidence: r1 and r2 multitier, r1 alt-cheaper: all 3 calls `finish_reason=length`, completion_tokens 4096, text_chars 0, so no tool call and the episode stopped with 0 actions ("model did not call a tool after nudges"). The same cap also truncated the first 1 to 2 calls in r1 warned-delayed, r1 warned-no-delay, r2 alt-cheaper. First-call completion tokens in the successful episodes were 2599 to 3889, close to the cap. The scenarios that fail are the ones with two tiers or a cheaper alternate, i.e. more to weigh.
Cause: src/supplychainworld/eval19.py:35 `MAX_OUTPUT_TOKENS = 4096` (reused by eval19_v2.py:109); nudge at src/supplychainworld/llm_adapter.py:494-504 says only "Reply with exactly one tool call and no prose." At temperature 0 the retry is near-identical (prompt grew by 15 tokens), so it repeats the truncation. The nudge does not say the reply was cut off.
Fix (new S01 version, beside old): when finish_reason is length with empty text, nudge with "Your last reply was cut off before a tool call. Keep your reasoning short and call one tool now"; allow a larger output cap for the first call; record this as a distinct stop reason (`truncated`) rather than `no_tool_call`; report agent_stopped-with-zero-actions as not scored, since verifier_feasible=true on an empty run says nothing.

### 2. read_scorecard refused in every completed episode (8 refusals, 7 of 7 completed episodes)
Evidence: r1 sudden-5d seq 9, day 5 of 5: `read_scorecard {}` -> `unavailable: scorecard requires completed episode`, then the model called advance_day and the episode completed. Same pattern on the last day of the 10-day episodes; r2 warned-delayed also tried it on day 6 and day 10.
Cause: the tool is listed from day 1 (src/supplychainworld/eval19.py:69, llm_adapter.py:195, "Only available once the episode is complete"); the rule text (agent_runner_v5.py:53) does not say how the episode becomes complete. The view shows `is_final_day: true, phase: action` and the model reads that as done. Refusal text (agent_runner_v5.py:80 mapping, runner reason) gives no hint that advance_day on the last day is the step that completes it.
Fix: refusal reason in v7: "scorecard not ready: the episode ends when you call advance_day on the final day (day N)". Also add a sentence to the description and system prompt. Optionally hide read_scorecard from the tool list until phase is complete, or have the final advance_day result say "episode complete, scorecard now readable".

### 3. Observation repeated in full on every step; prompt grows from about 5k to 24k tokens
Evidence: prompt tokens per call 5.3k, 12k, 19k, 23k, plateau about 24k (r1 warned-delayed); total prompt tokens about 300k per 10-day episode against about 10 to 19k completion tokens. The initial view is about 9.4k characters, most of it the rules and conventions block.
Cause: src/supplychainworld/llm_adapter.py:143 `memory_window=8`, and _observation (line 401) sends clock, state, rules and last_outcome each step; the rules/conventions block is also already in the system prompt (eval19_v3.py:35-38).
Fix: in the new version send rules once (system prompt) and send only the clock, state delta and last_outcome per step. This cuts cost and the chance of truncation in finding 1. Keep a no-leak test on the new view.

### 4. Warned scenarios reward acting on the alert, but the signal is qualitative and the model spends early
Evidence: warned-no-delay: both repeats bought expedite (8 units in r1, 4 in r2) on day 1 after "Possible delay on the primary PO (qualitative level, not a commitment)"; the delay never came; net cost 32 and 16 against maintain 0. warned-delayed r1 spent the full 40 budget (net 40, highest of all) by buying expedite 8 then alternate 2, against alternate_on_alert 24.
Cause: the observation gives a level (medium) and rate cards but nothing on how a signal resolves or on how recovery cost compares with the penalty exposure; the model has to guess. Not a bug, but the scenario cannot separate cautious from careless buying with a single signal.
Fix: show the penalty exposure per day late for each order in a line next to the offers (derived from visible rules only), and say when the signal is next updated if it is. Do not reveal delay_outcome.

### 5. Zero-quantity releases and idle days accepted, which inflate call counts
Evidence: `release_production {"quantity": 0}` accepted in r1 warned-delayed (day 4), r2 alt-cheaper (day 5), r2 warned-delayed (day 2). Days 5 to 10 in the 10-day episodes are mostly bare advance_day calls (10 advance_day per episode).
Cause: quantity schema `minimum: 0` (src/supplychainworld/eval19_v2.py s01_tools) and rule whole_units allows 0; no multi-day advance.
Fix: either drop the 0 release (skipping the tool is the same) or add an optional `days` argument to advance_day limited to days with no event; keeps the 6 x horizon call budget from being spent on nothing.

### 6. Prose refusal reasons are fine here, but the only refusal seen was the soft one
Evidence: no refusal for budget, window, units, or demand cap occurred in 10 episodes, so those texts were not exercised by this model. Do not read this as the texts being good.
Fix: keep the mutation/fuzz tests for those texts; add a scripted "wrong-turn" agent that provokes each refusal through the real runner in the live prompt path.

### 7. Run bookkeeping gaps
Evidence: summary prints `feasible: 10, completed: 7`, so a reader can take 10 of 10 as success. requests_used sums to 124 but telemetry lists 117 calls (the retry and preflight accounting differ). INR total 28.08 vs 27.00 summed from records.
Fix: add `scored` (completed and metrics present) beside `feasible` in the summary; reconcile requests and INR between telemetry, record and summary.

## Not found
No leak flags, no verifier/replay disagreement, no budget or stock violation, no hard violation codes, no agent_errors, no tool-argument schema errors.
Scripted baselines exist only for the 5 policy families in evidence/s01-v06/comparison.json; I did not rerun them.

## Top 5
1. Hidden reasoning exhausts the 4096 output cap and the nudge repeats (finding 1).
2. read_scorecard refused on the final day in 7 of 7 completed episodes; refusal gives no hint (finding 2).
3. Full observation resent every step, prompt up to 24k tokens (finding 3).
4. Qualitative warning invites early spend; costly in no-delay and one delayed run (finding 4).
5. "feasible" counts empty stopped runs; summary hides that (findings 1, 7).
