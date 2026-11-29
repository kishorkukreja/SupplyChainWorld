# eval19-3 S01 v0.6 stress test: baidu/ernie-5.5-flash-preview:free

Scope: findings about S01 (world, prompt, tools, refusals, checker), not about the model. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Software tests only: no model ability, generalization or training value is claimed.

Run: `scripts/run_eval19_v3_model.py --model baidu/ernie-5.5-flash-preview:free --live`, 10 episodes (5 fixtures x 2 repeats), one session, no resume needed. OpenRouter free tier, cost_usd 0.0 on every call. Requests: 137 HTTP requests = 126 model calls (including nudges) + 11 backoff retries after HTTP 429. No stop: the script's breaker never fired (`stopped: {}`), no 403. Summed latency about 785 s. Langfuse trace exported: 10 of 10. Nothing committed, no frozen file touched.

## Per-episode table
Columns: status | feasible | replay | leaks | invalid or refused | requests (calls) | length-cut calls | 429 retries | trace.

| episode | status | feas | replay | leaks | invalid | req (calls) | cut | 429 | trace |
|---|---|---|---|---|---|---|---|---|---|
| r1 sudden-5d | complete | yes | yes | none | 0 | 9 (9) | 0 | 0 | yes |
| r2 sudden-5d | complete | yes | yes | none | 0 | 11 (9) | 0 | 2 | yes |
| r1 warned-delayed-10d | complete | yes | yes | none | 0 | 16 (15) | 1 | 1 | yes |
| r2 warned-delayed-10d | complete | yes | yes | none | 0 | 19 (16) | 1 | 3 | yes |
| r1 warned-no-delay-10d | complete | yes | yes | none | 0 | 13 (13) | 0 | 0 | yes |
| r2 warned-no-delay-10d | complete | yes | yes | none | 0 | 16 (15) | 1 | 1 | yes |
| r1 multitier-cancel-10d | complete | yes | yes | none | 0 | 18 (17) | 0 | 1 | yes |
| r2 multitier-cancel-10d | agent_stopped | yes | yes | none | 0 | 4 (3) | 3 | 1 | yes |
| r1 alt-cheaper-10d | complete | yes | yes | none | 0 | 15 (14) | 0 | 1 | yes |
| r2 alt-cheaper-10d | complete | yes | yes | none | 0 | 16 (15) | 0 | 1 | yes |

Totals: completed 9, feasible 10 (one is a zero-action stop, so scored 9, not 10), replayed 10, leaks 0 (observation_leaks and leak_flags empty), invalid or refused actions 0 of 126 calls, agent_errors 0, hard violation codes none. One accepted zero-quantity release (r2 alt-cheaper).

## Checker metrics, completed episodes (PROVISIONAL, never blended)
Order: net_cost, service_penalties, otif_orders_met, unit_days_late, primary_reliance_pct, ending_cover_days_floor. Baselines from evidence/s01-v06/comparison.json, order maintain / expedite / alternate / combo / staged_revisit, net cost only.

- sudden-5d r1, r2: 24, 0, 1, 0, 50, 2. Baselines 18/32/24/28/36. Equals alternate_on_alert on every metric.
- warned-delayed r1: 24, 0, 1, 0, 50, 2. Baselines 30/32/24/28/36. Equals alternate_on_alert.
- warned-delayed r2: 32, 0, 1, 0, 66, 1. Same net cost as expedite_on_alert (32), costlier than alternate (24); it bought alternate 4 plus expedite 4, which does not match combo (28).
- warned-no-delay r1: 0, 0, 1, 0, 100, 0. Only released production; equals maintain (0), the cheapest here since the delay never comes.
- warned-no-delay r2: 32, 0, 1, 0, 100, 0. Expedite 8 on day 1 on the qualitative warning; equals expedite_on_alert. Baselines 0/32/24/28/16.
- multitier r1: 52, 13, 1, 12, 50, 1. Baselines 67/60/37/36/64. Penalties 13 and unit_days_late 12 equal alternate_on_alert, but net cost is 15 higher because of an extra expedite 15 (alternate 4 + 4, expedite 3). Better than maintain, expedite, staged_revisit; worse than alternate and combo.
- alt-cheaper r1, r2: 30, 6, 0, 4, 50, 2. Baselines 78/98/30/58/102. Equals alternate_on_alert on every metric (best on net cost).
- multitier r2: not scored (zero actions).

## Repeat or different from sarvam-105b
- read_scorecard final-day refusal: NOT repeated. The model never called read_scorecard (tool use is only commit_recovery, release_production, advance_day), so 0 refusals. The S01 cause (rule text does not say advance_day on the last day completes the episode) was not exercised, so it is not shown fixed.
- Output cap truncation: repeated, milder. 6 of 126 calls ended `finish_reason=length` (4096 completion tokens, text_chars 0): 1 each in r1 warned-delayed, r2 warned-delayed, r2 warned-no-delay (all recovered on the nudge retry), and 3 of 3 in r2 multitier (episode lost, stop_reason no_tool_call, 0 actions).
- Full observation resent every step: repeated. Prompt tokens 4.9k to 5.1k on call 1, plateau about 20k to 24k from about day 4 (memory window 8); roughly 150k to 260k prompt tokens per 10-day episode against a few thousand completion tokens, most calls being 14 to 24 token tool calls.

## New or different findings

### 1. multitier-cancel-10d is the lost episode for both models
Evidence: sarvam lost it in both repeats, ernie in r2 (3 of 3 calls cut at 4096, 0 actions). Ernie r1 on the same fixture needed 2814 then 3553 tokens before its first calls. Different from sarvam: the nudge retry worked in the other 3 truncated ernie calls, so the retry is not always an identical failure.
Cause: src/supplychainworld/eval19.py:35 MAX_OUTPUT_TOKENS = 4096; src/supplychainworld/llm_adapter.py:499-504 nudge "Reply with exactly one tool call and no prose." does not say the reply was cut off; max_nudges=2 (llm_adapter.py:145). multitier has the densest observation (two tiers, cancel window).
Suggestion (new version beside old): length-aware nudge ("Your last reply was cut off before a tool call. Keep reasoning short and call one tool now"), distinct stop reason `truncated`, optional larger cap on call 1 only, summary reports zero-action stops as not scored.

### 2. HTTP 429 backoffs are counted as requests
Evidence: requests_used 137 versus 126 model calls; 11 requests were waits after 429 (5 s, then 10 s) in 8 of 10 episodes (r2 warned-delayed had 3). r2 sudden-5d shows req 11 for 9 calls. Any request budget is consumed by retries.
Cause: telemetry `http_requests` includes retries (calls[].retries in the episode JSON; retry loop near llm_adapter.py:248).
Suggestion: summary prints `model_calls`, `retries_429` and `http_requests` separately and the plan states whether retries count. Run bookkeeping, not a world defect.

### 3. Same warning, different decisions
Evidence: warned-no-delay r1 held (net 0), r2 expedited 8 (net 32). Warned-delayed r1 alternate 8 (24), r2 alternate 4 + expedite 4 (32). Service was met in all four; only cost and ending cover (0 versus 1) differ.
Cause: observation gives a medium qualitative signal and rate cards but no per-day penalty exposure next to the offers, and no cost line for the case where the delay does not happen (as in sarvam finding 4).
Suggestion: add a derived exposure line from visible rules only (never delay_outcome) and keep a no-leak test on the new view.

### 4. Zero-quantity release accepted, bare advance_day dominates
Evidence: r2 alt-cheaper `release_production {"quantity": 0}` accepted. About 80 of 126 calls are advance_day, each carrying a 20k-token prompt for a 14 to 24 token reply.
Cause: quantity minimum 0 (eval19_v2 s01_tools); no multi-day advance. Same as sarvam finding 5.
Suggestion: optional `days` on advance_day up to the next event, or drop 0 from the release schema.

## Not found
No refused or invalid actions of any category (budget, window, units, cancel, demand cap), so none of those refusal texts were exercised by this model; do not read this as them being good. No leak flags, no verifier or replay disagreement, no stock or budget violation, no tool-schema errors, no agent_errors. Scripted baselines were not rerun.

## Top findings
1. multitier-cancel-10d hits the 4096-token cap for both models; nudge text does not say the reply was cut off.
2. read_scorecard refusal not repeated (never called); the rule-text gap is unverified, not fixed.
3. 429 retries are 11 of 137 requests; report them separately.
4. Same warning, split decisions (hold versus expedite, alternate versus mixed); add exposure and no-delay cost lines.
5. Summary "feasible 10" includes the zero-action stop; add a `scored` count (9 here).
