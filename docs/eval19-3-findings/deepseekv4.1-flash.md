# eval19-3 S01 v0.6 stress test: deepseekv4.1-flash-1017 (Sarvam, paid)

Scope: findings about S01 (world, prompt, tools, refusals, checker), not about the model. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Software tests only: no model ability, generalization or training value is claimed.

Run: `scripts/run_eval19_v3_model.py --model deepseekv4.1-flash-1017 --live`, 10 episodes (5 fixtures x 2 repeats), one session, no resume needed. Sarvam spend for this model: INR 20.38 (sum of episode records; whole shared ledger at end 85.73 of the 10000 cap, all four earlier Sarvam-billed runs included). 70 model calls = 70 HTTP requests, 0 retries, no 402, no 429, `stopped: {}`. Langfuse trace exported 10 of 10. Nothing committed; no frozen file or plan touched.

## Per-episode table
Columns: status | feasible | replay | leaks | refused | calls (http) | length-cut calls | INR | trace.

| episode | status | feas | replay | leaks | refused | calls | cut | INR | trace |
|---|---|---|---|---|---|---|---|---|---|
| r1 sudden-5d | complete | yes | yes | none | 0 | 9 (9) | 0 | 2.44 | yes |
| r2 sudden-5d | complete | yes | yes | none | 0 | 10 (10) | 1 | 2.73 | yes |
| r1 warned-delayed-10d | agent_stopped, 0 actions | yes | yes | none | 0 | 3 (3) | 3 | 1.06 | yes |
| r2 warned-delayed-10d | agent_stopped, 0 actions | yes | yes | none | 0 | 3 (3) | 3 | 1.06 | yes |
| r1 warned-no-delay-10d | agent_stopped, 0 actions | yes | yes | none | 0 | 3 (3) | 3 | 1.06 | yes |
| r2 warned-no-delay-10d | agent_stopped, 0 actions | yes | yes | none | 0 | 3 (3) | 3 | 1.06 | yes |
| r1 multitier-cancel-10d | agent_stopped, 0 actions | yes | yes | none | 0 | 3 (3) | 3 | 1.07 | yes |
| r2 multitier-cancel-10d | agent_stopped, 0 actions | yes | yes | none | 0 | 3 (3) | 3 | 1.07 | yes |
| r1 alt-cheaper-10d | complete | yes | yes | none | 0 | 15 (15) | 1 | 4.56 | yes |
| r2 alt-cheaper-10d | complete | yes | yes | none | 0 | 14 (14) | 0 | 4.27 | yes |

Totals: completed 4, scored 4 (6 zero-action stopped runs are not scored), summary shows feasible 10, replayed 10, leaks 0, agent_errors 0, invalid actions 0, hard violation codes none. Cut calls: 22 of 70 (all `finish_reason=length`, 4096 completion tokens, text_chars 0). Stop reason on the 6 lost runs: `no_tool_call`, "model did not call a tool after nudges".

## Checker metrics, 4 completed episodes (PROVISIONAL, never blended)
Order: net_cost, service_penalties, otif_orders_met, unit_days_late, cancelled_order_value, primary_reliance_pct, ending_cover_days_floor. Baselines from evidence/s01-v06/comparison.json (maintain / expedite / alternate / combo / staged_revisit), not rerun.
- sudden-5d r1, r2 (identical): 24, 0, 1, 0, 0, 50, 2. Alternate 8 on day 1, releases 4 on days 1, 2, 3. Equals alternate_on_alert (baselines 18/32/24/28/36).
- alt-cheaper r1, r2 (identical): 30, 6, 0, 4, 0, 50, 2. Alternate 8 on day 1. Equals alternate_on_alert; every scripted policy has otif 0 here, so 0 is the ceiling in this fixture.
- No metrics for the 6 stopped runs. Baselines for those fixtures exist but there is nothing to compare.

## Known findings: repeat or not
- Truncation at max_tokens plus weak nudge: REPEATED, and the worst of the five models. 22 of 70 calls cut (31 percent). 6 of 10 episodes lost with 0 actions (sarvam-105b lost 3, glm and nemotron lost 0). See new finding 1.
- Final-day read_scorecard refusal: NOT repeated. 0 refusals; the model never called read_scorecard and ended each run with advance_day. Of the five models, sarvam and nemotron hit it; this one, ernie and glm did not. The trap is still open for any model that tries it; this run neither confirms nor fixes it.
- Full observation resent each step: REPEATED. Completed runs used 122k to 235k prompt tokens against 6.6k to 10.4k completion tokens. Cause llm_adapter.py:143 memory_window=8 and _observation (llm_adapter.py:401). Lost runs resent the same 5.3k prompt three times.
- Qualitative alert, split decisions: cannot be assessed; no warned-* run produced an action. Split behaviour is hidden by the truncation loss (finding 1).
- Bare advance_day: REPEATED, 10 of 14 calls (10-day) and 5 of 9 or 10 (5-day).
- Summary counting empty runs as feasible: REPEATED and now very visible. Summary row reads `completed 4, feasible 10` with no `scored` field (eval19_v3_run.py:373 path unchanged). A reader sees 10 feasible with 6 empty runs.
- cancelled_order_value 320: not seen (no multitier run completed); the explanation from the nemotron report (world auto-cancel, dynamic_v6.py:67-69) stands, not re-tested here.
- Low net cost hiding missed service: alt-cheaper 30 with otif 0 and 6 penalties is the baseline-best on net cost yet misses service; unchanged. Nothing new.
- Refusal texts for budget, window, units, demand cap: NOT exercised (0 refusals of any kind). Not provoked.

## New or different findings

### 1. Output cap is hit on the first calls of the harder fixtures; 6 of 6 warned and multitier episodes lost
Evidence: every episode of warned-delayed, warned-no-delay and multitier-cancel (6 of 6) had all 3 calls `length` at 4096 completion tokens, text_chars 0, then stopped with 0 actions (12288 completion tokens, about INR 1.07 each, INR 6.38 wasted). The two simplest fixtures (sudden-5d, alt-cheaper) started fine or recovered after one cut (r2 sudden call 1 cut, call 2 ok at 2239 tokens; r1 alt-cheaper call 1 cut, call 2 ok at 2425). First calls that succeeded used 2239 to 3329 completion tokens, so the successful margin to the cap is 20 to 45 percent. After the first call, completion tokens drop to 24 to 1431, so the cap only bites at the opening decision. The pattern follows the amount of structure in the opening view (alert, second tier, cheaper alternate), as with sarvam finding 1.
Cause: eval19.py:35 `MAX_OUTPUT_TOKENS = 4096` and llm_adapter.py:145 `max_nudges=2`, nudge text at llm_adapter.py:504 ("exactly one tool call, no prose") does not say the reply was cut off; at identical inputs the repeat is cut again (llm_adapter.py:495-501 sets stop_reason `no_tool_call`). A cut with empty text is treated like a prose reply.
Suggestion (new S01 version beside old, e.g. a v7 runner config): (a) first-call output cap 8192 or 16000, since the opening decision is where the reasoning goes; (b) on `finish_reason=length` and empty text, nudge with "Your last reply was cut off before a tool call. Think briefly and call one tool now" and raise the cap per nudge; (c) separate stop reason `truncated` from `no_tool_call`; (d) a separate nudge budget for cut replies; (e) property or fuzz test: a fake transport that returns length-cut replies N times must end in a recorded `truncated` stop, never be graded as a policy; (f) record `length_cut_calls` in the summary. Note this is a harness cap, so a cut run says nothing about the world.

### 2. Zero-action runs are indistinguishable from successes in the headline numbers
Evidence: summary shows `feasible 10, replayed 10, leaks 0, completed 4`; the 6 stopped runs have grade `verifier_feasible true`, `replay_reproduced true`, no metrics. Same as sarvam finding 1 and 7, now at 60 percent of a model's runs.
Cause: verifier accepts the empty run as feasible (correct, nothing violates a rule); the summary row has no `scored` or `stopped` count (eval19_v3_run.py:373).
Suggestion: add `scored`, `agent_stopped`, `length_cut_calls`, `model_calls`, `http_requests`, `inr` columns to the summary; render "feasible (empty run)" as not scored in any table. Test: summary of a state with only stopped runs must print scored 0.

### 3. Paid-run cost accounting: usd shown beside INR
Evidence: telemetry `cost_usd` is nonzero (0.012 to 0.054 per episode) and `cost_ceiling_usd` 117.65, while the per-episode cap is in INR (`sarvam_inr_this_episode` 1.06 to 4.56). Both are present and consistent in magnitude, so the double unit could confuse a reader of the OpenRouter-era rule "cost_usd must be 0".
Suggestion: in the report and summary label the unit, show INR for Sarvam rows and keep `cost_usd` only as derived; add a check that sum of per-episode INR equals the ledger delta (here 20.38 by records; the shared total 85.73 includes earlier models and preflight pings, so a per-model delta line would help).

### 4. Wasted spend on a known failure
Evidence: when call 1 is cut, calls 2 and 3 repeat the same prompt and are cut again (6 of 6 lost runs). The 2 first-call cuts that recovered (r2 sudden, r1 alt-cheaper) did so on nudge 1.
Suggestion: pair with finding 1(b): do not resend an identical request after a cut; change the cap or the instruction, and fail early after one unchanged repeat to save spend.

## Not found
No leak flags or observation_leaks, no verifier or replay disagreement, no stock or budget violation, no tool-argument errors, no agent_errors, no refusals of any category, no 402 or 429, no cap issue (INR 85.73 of 10000 shared). Mid-episode truncation did not occur in this run.

## Top findings
1. 6 of 10 episodes lost with 0 actions: three consecutive 4096-token cuts on the opening call of every warned and multitier fixture (22 of 70 calls cut); nudge does not mention the cut.
2. Summary still shows `feasible 10` for 6 empty runs; no `scored` field.
3. Read_scorecard refusal not triggered by this model; refusal texts for budget, window, units, demand cap untested again.
4. Prompt resent every step (122k to 235k prompt tokens per completed episode); 10 of 14 calls bare advance_day.
