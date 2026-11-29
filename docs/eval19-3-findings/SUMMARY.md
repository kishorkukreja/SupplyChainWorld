# S01 stress test across six models: grouped findings

Date: 2026-11-28. World and checker: S01 v0.6, run through the committed eval19-3 plan, one model at a time, 2 repeats on each of 5 fixtures (10 episodes per model). All business numbers are PROVISIONAL, needs practitioner value. Owner review only. Nothing here is a claim about model ability, generalization or training value. These runs test the scenario, not the models.

## What ran

| Model | Provider | Episodes completed | Scored | Notes |
|---|---|---|---|---|
| sarvam-105b | Sarvam | 7 of 10 | 7 | 3 lost to the output cap (0 actions) |
| baidu/ernie-5.5-flash-preview:free | OpenRouter | 9 of 10 | 9 | 1 lost to the output cap; 11 HTTP 429 retries |
| glm5.3-flash | Sarvam | 10 of 10 | 10 | 7 of 140 calls cut at the cap |
| nvidia/nemotron-3-ultra-550b-a55b:free | OpenRouter | 10 of 10 | 10 | 4 of 140 calls cut at the cap |
| deepseekv4.1-flash-1017 | Sarvam | 4 of 10 | 4 | 6 lost to the output cap (22 of 70 calls cut) |
| google/gemma-4-31b-it:free | OpenRouter | 0 of 10 | 0 | upstream 429 shared pool; no data (see the Gemma report) |

Sarvam spend so far: about INR 86 of the INR 10000 cap. OpenRouter spend: USD 0. Langfuse traces: exported for every episode that ran. The verifier accepted every run and replay reproduced every run, with no leaks, so the checker side held up. The problems are in what the scenario shows and tells the model, and in how the harness reports.

## Findings, grouped (most evidence first)

### G1. Output cap cuts the opening decision (lost 10 episodes across 3 models)
- Evidence: 15 of 117 calls (sarvam-105b), 6 of 126 (Ernie), 7 of 140 (glm), 4 of 140 (Nemotron), 22 of 70 (deepseek) ended at exactly 4096 completion tokens with empty text. Deepseek lost all 6 warned and multitier episodes after three cuts in a row on the first call.
- Cause: `eval19.py:35` (cap 4096), `llm_adapter.py:145` (`max_nudges=2`), nudge text at `llm_adapter.py:499-504` says only "exactly one tool call", never that the reply was cut off. A repeat at temperature 0 gives the same cut. An empty cut reply is classed as `no_tool_call`.
- Suggestion: length-aware nudge that says the reply was cut and asks for a short decision; cap that grows per nudge; separate budget for cut replies; record `truncated` as its own stop reason.

### G2. `read_scorecard` refused on the final day (7 of 7 completing sarvam-105b episodes, 5 of 10 Nemotron episodes)
- Cause: the tool is listed from day 1 (`eval19.py:69`), the view shows `is_final_day: true`, but the episode only completes on `advance_day` (`agent_runner_v5.py:53`, `:80`). The refusal ("scorecard requires completed episode") gives no way forward.
- Suggestion: one sentence in the rules, the tool description and the refusal ("on the final day call advance_day to finish; the scorecard is available after that"), or do not list the tool until complete.

### G3. The qualitative alert gives split decisions on identical input
- Evidence: warned-no-delay: hold vs expedite or alternate across repeats (Sarvam, Ernie, glm). warned-delayed: expedite only (missed service) vs expedite plus alternate (met service, whole budget spent).
- Cause: "Possible delay ... not a commitment" with no per-day cost of lateness shown next to the offers.
- Suggestion: show penalty exposure per day late and the cost of buying early next to the offers, derived only from visible rules. Do not reveal whether the delay happens.

### G4. Reporting hides what matters
- `summarize` counts zero-action stopped runs as feasible and has no `scored` column (`eval19_v3_run.py:373`). Gemma showed `feasible 2, replayed 2` for two empty error runs.
- Net cost alone is misleading: low net cost can hide missed service (glm multitier r1: net 34, below every scripted baseline, with 22 penalties and 20 late unit-days).
- 429 retries count in `requests_used`; telemetry on errored calls disagrees with itself (`requests_used` 3, `http_requests` 0).
- Cost fields mix units (USD `cost_usd` beside INR).
- Suggestion: report `scored`, `agent_stopped`, `agent_errors`, `length_cut_calls`, `model_calls`, `retries_429`, `http_requests`, INR; always print otif, penalties and cancelled value next to net cost.

### G5. Observation resent in full every step
- Prompt grows from about 5k to about 24k tokens (about 300k prompt tokens per 10-day episode). Rules and conventions already sit in the system prompt. About 60 percent of calls are bare `advance_day` (`llm_adapter.py:143`, `:401`).
- Suggestion: send a delta after the first observation; add an optional `days` argument to `advance_day` so quiet days take one call.

### G6. Smaller world and tool findings
- A zero-quantity release is accepted (Ernie, Sarvam). Suggestion: refuse it, or drop 0 from the schema.
- `cancelled_order_value` of 320 on multitier-cancel appears with no cancel action. Cause is the world's standard-tier auto-cancel (`dynamic_v6.py:67-69`), shared by the scripted baselines. Suggestion: label it world-caused and add `cancelled_by` per order.
- Multitier-cancel is the fixture that loses the most runs and costs the most (net 52 to 73 against 36 to 37 for the scripted baselines).

### G7. Not exercised by any model
The refusal texts for budget, window, units and demand cap were never triggered, so nothing is known about whether they are clear. Needs a targeted test (a scripted bad action), not another model run.

### G8. Free-model access
Gemma 4 31B, Gemma 4 26B and Particle returned HTTP 429 "temporarily rate-limited upstream, shared pool" on 2026-11-28, so no Gemma data exists yet. The breaker in `run_eval19_v3.py` is count based and stores no retry-after or time, so a later resume cannot tell whether to retry.

## What to build, by who has to decide

| Change | Touches | Who decides |
|---|---|---|
| G1 length-aware nudge, grown cap, `truncated` reason (new adapter version beside `llm_adapter`) | model-call adapter | Kish (sensitive: adapters that make model calls) |
| G2 rules, tool description and refusal text | prompt, tool text | normal review |
| G3 penalty exposure line in the observation | world view, `dynamic_v6` successor | normal review plus the no-leak test |
| G4 new summary and reporting module | reporting only | normal review |
| G5 delta observation, `days` on `advance_day` | runner, tool schema | Kish if it changes the world; otherwise normal |
| G6 refuse zero-quantity, `cancelled_by` | world and checker | Kish (verifier / checker change) |
| G7 targeted refusal-text tests | tests | normal review |
