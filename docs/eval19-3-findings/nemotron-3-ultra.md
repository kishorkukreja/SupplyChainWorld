# eval19-3 S01 v0.6 stress test: nvidia/nemotron-3-ultra-550b-a55b:free

Scope: findings about S01 (world, prompt, tools, refusals, checker), not about the model. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Software tests only: no model ability, generalization or training value is claimed.

Run: `scripts/run_eval19_v3_model.py --model nvidia/nemotron-3-ultra-550b-a55b:free --live`, 10 episodes (5 fixtures x 2 repeats), one session, no resume needed. OpenRouter free tier, cost_usd 0.0 on every call. 140 model calls = 140 HTTP requests, 0 retries (no 429, no 403, no breaker, `stopped: {}`). 4 of 140 calls ended `finish_reason=length` (all at 4096 completion tokens, text_chars 0). Langfuse trace exported 10 of 10. Nothing committed, no frozen file or plan touched.

## Per-episode table
Columns: status | feasible | replay | leaks | refused | calls (http) | length-cut | trace.

| episode | status | feas | replay | leaks | refused | calls | cut | trace |
|---|---|---|---|---|---|---|---|---|
| r1 sudden-5d | complete | yes | yes | none | 1 (read_scorecard, day 5) | 10 (10) | 0 | yes |
| r2 sudden-5d | complete | yes | yes | none | 1 (read_scorecard, day 5) | 10 (10) | 0 | yes |
| r1 warned-delayed-10d | complete | yes | yes | none | 0 | 14 (14) | 0 | yes |
| r2 warned-delayed-10d | complete | yes | yes | none | 0 | 15 (15) | 0 | yes |
| r1 warned-no-delay-10d | complete | yes | yes | none | 0 | 13 (13) | 0 | yes |
| r2 warned-no-delay-10d | complete | yes | yes | none | 1 (read_scorecard, day 10) | 14 (14) | 0 | yes |
| r1 multitier-cancel-10d | complete | yes | yes | none | 1 (read_scorecard, day 10) | 18 (18) | 3 | yes |
| r2 multitier-cancel-10d | complete | yes | yes | none | 1 (read_scorecard, day 10) | 18 (18) | 1 | yes |
| r1 alt-cheaper-10d | complete | yes | yes | none | 0 | 14 (14) | 0 | yes |
| r2 alt-cheaper-10d | complete | yes | yes | none | 0 | 14 (14) | 0 | yes |

Totals: completed 10, scored 10 (no zero-action run), feasible 10, replayed 10, leaks 0, agent_errors 0, hard violation codes none. 5 refused actions, all category `unavailable`, reason "scorecard requires completed episode". No zero-quantity release.

## Checker metrics, completed episodes (PROVISIONAL, never blended)
Order: net_cost, service_penalties, otif_orders_met, unit_days_late, cancelled_order_value, primary_reliance_pct, ending_cover_days_floor. Baselines from evidence/s01-v06/comparison.json (maintain / expedite / alternate / combo / staged_revisit), not rerun.

- sudden-5d r1, r2: 24, 0, 1, 0, 0, 50, 2. Alternate 8 on day 1. Baselines 18/32/24/28/36. Equals alternate_on_alert.
- warned-delayed r1: 32, 12, 0, 8, 0, 100, 0. Expedite 4 on day 2 only; service missed. Baselines 30/32/24/28/36, penalties 30/0/0/0/0.
- warned-delayed r2: 40, 0, 1, 0, 0, 100, 0. Expedite 4 on day 1 and 4 on day 3, budget fully spent (unused 0). Service met, but the highest net cost of any policy shown (staged_revisit 36).
- warned-no-delay r1, r2: 0, 0, 1, 0, 0, 100, 0. Held both times; equals maintain (cheapest here).
- multitier r1: 58, 38, 1 of 2 orders, 36, 320, 100, 0. Expedite 4 on day 2. Baselines 67/60/37/36/64; penalties 67/28/13/8/28.
- multitier r2: 73, 35, 1 of 2, 33, 320, 100, 0. Expedite 4 then 3. Higher net cost than every scripted policy including maintain (67).
- alt-cheaper r1, r2: 30, 6, 0, 4, 0, 50, 2. Alternate 8 on day 1; equals alternate_on_alert (best of its row). Every scripted policy has otif 0 here, so 0 is the ceiling in this fixture.

## Known findings: repeat or not
- Final-day read_scorecard refusal: REPEATED in 5 of 10 episodes (5 of 5 final-day attempts refused), same sequence as sarvam: view shows `is_final_day: true, phase: action`, model calls read_scorecard, is refused, then calls advance_day and the episode completes. Cause as in sarvam finding 2 (eval19.py:69 tool listed from day 1, agent_runner_v5.py:53 rule text silent on how the episode completes, refusal text has no hint). Ernie and glm never called it, so this is the second model to exercise it.
- Output cap truncation: REPEATED, mild. 4 of 140 calls cut at 4096 with no text, 2 episodes (both multitier-cancel). r1 multitier: cut on calls 1 and 2 (consecutive), recovered on call 3, which is exactly max_nudges=2 (llm_adapter.py:145), then a third cut at call 7 mid-episode that recovered on the first nudge. No episode lost. Nudge text unchanged (llm_adapter.py:504) and still does not say the reply was cut off. Non-cut first calls used 0.9k to 3.8k completion tokens.
- Full observation resent every step: REPEATED. Prompt tokens 145k to 338k per episode against 2.0k to 24.6k completion tokens; 83 of 140 calls are advance_day. Cause llm_adapter.py:143 memory_window=8 and _observation (llm_adapter.py:401).
- Qualitative alert, split decisions: REPEATED. warned-delayed r1 expedite 4 (service missed) versus r2 expedite 4+4 (service met, 40); warned-no-delay both held (0) this time.
- Bare advance_day: REPEATED, 10 of 14 to 18 calls per 10-day episode (5 of 10 in 5-day).
- Summary counting empty runs as feasible: code path unchanged (eval19_v3_run.py:373), not triggered here (no zero-action run), still no `scored` field in the summary rows.
- cancelled_order_value 320 with no cancel action: EXPLAINED, see new finding 1.
- Low net cost hiding missed service: PARTLY. multitier r1 (58) is below maintain (67) and expedite (60) but carries 38 penalties and otif 1 of 2; see new finding 3.
- 429 retries: none this run (ernie had 11), so no retry accounting question.

## New or different findings

### 1. cancelled_order_value 320 is a world rule, not an agent action (resolves glm finding 2)
Evidence: both nemotron multitier runs show cancelled_units 4 and cancelled_order_value 320 with tools used only release_production, commit_recovery, advance_day, read_scorecard. The scripted baselines show the same 320 for maintain, expedite_on_alert and staged_revisit, and 0 for alternate and combo.
Cause: src/supplychainworld/dynamic_v6.py:67-69, a cancel_after tier (standard, order S1) cancels undelivered units at the close of due_day + cancel_days_after_due. The metric is world-caused, driven by late supply, and the checker output does not say so. 4 units x 80 = 320.
Suggestion (new version beside old): rename or annotate it as `auto_cancelled_order_value (world rule)`, add `cancelled_by: world_rule` per order in the scorecard, and add a property test that cancelled units > 0 implies a due_day + cancel_days_after_due rule hit. Show the cancel date (day) beside the standard order in the observation view so a reader can see the clock.

### 2. multitier: expedite is dominated and no run used the alternate
Evidence: both repeats bought only expedite (4; 4+3) and missed the standard order (S1 delivered 4 of 8, cancelled 4, penalties 38 and 35). Net 58 and 73 versus alternate 37 and combo 36. r2 spent 38 on expedite and still ended above maintain (67).
Cause: not a defect, but the observation shows the key order protected and the standard order exposed with no line comparing penalty plus cancel exposure against recovery cost. Same gap as sarvam finding 4 and ernie finding 3.
Suggestion: a derived line per order from visible rules only (penalty per day, cancel day, value lost on cancel), no delay_outcome. Keep a no-leak test on the new view.

### 3. Cost and service still need to be read together
Evidence: multitier r1 net 58 beats maintain 67 and expedite 60 yet otif is 1 of 2 and 36 unit-days late; warned-delayed r2 has service met (otif 1) at the highest net cost (40); warned-delayed r1 has net 32 (above maintain 30) with otif 0.
Cause: net_cost folds penalties in; otif and cancelled value are separate keys.
Suggestion: the report format prints otif, penalties and cancelled value next to net_cost and ranks on service first. Add a `service_met` boolean to the summary row.

### 4. Truncation can hit mid-episode and consecutively, with exactly zero margin
Evidence: r1 multitier cut on calls 1 and 2 then recovered at the second nudge (limit), later cut again at call 7. Same pattern as glm (two consecutive cuts) but worse in that it used the full nudge allowance.
Cause: eval19.py:35 MAX_OUTPUT_TOKENS = 4096; llm_adapter.py:145 max_nudges=2; nudge text at :504.
Suggestion: as in glm report (length-aware nudge, cap that grows 50 percent per nudge, distinct stop reason `truncated`, cut count in summary). A nudge budget of 2 should not be shared between "no tool" and "cut" cases.

### 5. Bookkeeping is clean this run
Evidence: model_calls = http_requests = requests_used per episode, retries 0, cost_usd 0.0, usage_complete true on all 10. Per-call completion tokens are in telemetry.calls[].usage (not a top-level field), so a reader must dig for them; the summary shows only completed/feasible/replayed/leaks.
Suggestion: add `scored`, `service_met`, `length_cut_calls`, `model_calls` and `http_requests` columns to the summary.

## Not found
No refusal for budget, window, units, demand cap or cancel category was triggered, so those texts were not exercised; do not read this as them being good. No leak flags or observation_leaks, no verifier or replay disagreement, no stock or budget violation, no tool-argument errors, no agent_errors, no 429 or 403.

## Top findings
1. read_scorecard refused on the final day in 5 of 10 episodes (5 of 5 attempts) with no hint how the episode completes; second model to hit it.
2. cancelled_order_value 320 is the standard-tier auto-cancel rule (dynamic_v6.py:67-69), matches baselines, needs labelling as world-caused.
3. multitier: both runs expedite-only, net 58 and 73, above alternate (37) and combo (36); the view lacks a penalty and cancel exposure line.
4. Truncation at 4096 hit 2 multitier episodes, once at the nudge limit; no episode lost; nudge does not say it was cut off.
5. Prompt resent each step (145k to 338k prompt tokens per episode, 83 of 140 calls bare advance_day); summary lacks `scored` and `service_met`.
