# eval19-3 S01 v0.6 stress test: glm5.3-flash (Sarvam)

Scope: findings about S01 (world, prompt, tools, refusals, checker), not about the model. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Software tests only: no model ability, generalization or training value is claimed.

Run: `scripts/run_eval19_v3_model.py --model glm5.3-flash --live`, 10 episodes (5 fixtures x 2 repeats), one session, no resume needed, no stop (`stopped: {}`, no 402). Sarvam spend INR 37.28 (shared ledger total now 65.36 after sarvam-105b 28.08; cap INR 10000). Calls: 140 model calls = 140 HTTP requests, 0 retries (no 429, no 5xx). 7 of 140 calls ended `finish_reason=length`. Langfuse trace exported 10 of 10. Nothing committed, no frozen file or plan touched.

## Per-episode table
Columns: status | feasible | replay | leaks | refused | calls (http, retries) | length-cut | INR | trace

| episode | status | feas | replay | leaks | refused | calls | cut | INR | trace |
|---|---|---|---|---|---|---|---|---|---|
| r1 sudden-5d | complete | yes | yes | none | 0 | 9 (9, 0) | 0 | 1.93 | yes |
| r2 sudden-5d | complete | yes | yes | none | 0 | 11 (11, 0) | 1 | 2.68 | yes |
| r1 warned-delayed-10d | complete | yes | yes | none | 0 | 15 (15, 0) | 1 | 4.22 | yes |
| r2 warned-delayed-10d | complete | yes | yes | none | 0 | 14 (14, 0) | 0 | 3.73 | yes |
| r1 warned-no-delay-10d | complete | yes | yes | none | 0 | 14 (14, 0) | 0 | 3.72 | yes |
| r2 warned-no-delay-10d | complete | yes | yes | none | 0 | 16 (16, 0) | 2 | 4.10 | yes |
| r1 multitier-cancel-10d | complete | yes | yes | none | 0 | 16 (16, 0) | 1 | 4.57 | yes |
| r2 multitier-cancel-10d | complete | yes | yes | none | 0 | 16 (16, 0) | 2 | 4.64 | yes |
| r1 alt-cheaper-10d | complete | yes | yes | none | 0 | 15 (15, 0) | 0 | 4.09 | yes |
| r2 alt-cheaper-10d | complete | yes | yes | none | 0 | 14 (14, 0) | 0 | 3.59 | yes |

Totals: completed 10, scored 10 (no zero-action runs), feasible 10, replayed 10, leaks 0, invalid or refused actions 0 of 140 calls, agent_errors 0, hard violation codes none. Tools used: only commit_recovery, release_production, advance_day. One accepted zero-quantity release (r2 warned-no-delay day 2).

## Checker metrics, completed episodes (PROVISIONAL, never blended)
Order: net_cost, service_penalties, otif_orders_met, unit_days_late, cancelled_order_value, primary_reliance_pct, ending_cover_days_floor. Baseline net cost from evidence/s01-v06/comparison.json (as quoted in the earlier reports), order maintain / expedite / alternate / combo / staged_revisit; I did not rerun them.

- sudden-5d r1: 24, 0, 1, 0, 0, 50, 2. Baselines 18/32/24/28/36. Equals alternate_on_alert.
- sudden-5d r2: 28, 0, 1, 0, 0, 66, 1. Alternate 4 plus expedite 4 on day 1; equals combo (28).
- warned-delayed r1: 28, 12, 0, 8, 0, 100, 0. Baselines 30/32/24/28/36. Service missed (otif 0); only expedite 4 bought, no alternate. Best of this fixture on cost only by accepting penalties.
- warned-delayed r2: 32, 12, 0, 8, 0, 100, 0. Same service miss, expedite 4 on day 2.
- warned-no-delay r1: 12, 0, 1, 0, 0, 66, 1. Alternate 4 on the qualitative warning. Baselines 0/32/24/28/16.
- warned-no-delay r2: 0, 0, 1, 0, 0, 100, 0. Held; equals maintain.
- multitier r1: 34, 22, 1, 20, 0, 66, 0. Baselines 67/60/37/36/64. Alternate 4 only; net cost below all five scripted policies, but with 22 penalties and 20 unit days late.
- multitier r2: 60, 28, 1, 28, 320, 100, 0. Expedite 8 on day 1; equals expedite_on_alert net cost. cancelled_order_value 320 although the agent never used a cancel action (it has none in the tool set it called), see finding 2.
- alt-cheaper r1: 45, 6, 0, 4, 0, 50, 2. Alternate 8 plus expedite 3 on day 2; worse than alternate_on_alert (30) by 15.
- alt-cheaper r2: 30, 6, 0, 4, 0, 50, 2. Equals alternate_on_alert on every metric.

## Known findings: repeat or not
- Final-day read_scorecard refusal: NOT repeated. The model never called read_scorecard, 0 refusals. As with ernie, the rule-text gap (agent_runner_v5.py:53 does not say advance_day on the last day completes the episode) is unexercised, not fixed.
- Output cap truncation: repeated, milder than sarvam-105b. 7 of 140 calls hit 4096 completion tokens with empty text (all cut calls were exactly 4096). Every episode recovered: the nudge worked after 1 cut (5 episodes) and after 2 consecutive cuts (r2 multitier, r2 warned-no-delay), so a third cut would have lost the episode (max_nudges=2, llm_adapter.py:145). Nudge text unchanged (llm_adapter.py:504) and still does not say the reply was cut off. Non-cut first calls used 1.9k to 3.7k completion tokens.
- Full observation resent every step: repeated. Prompt tokens 4.9k to 5.1k on call 1, 20k to 22k at the last call; 113k to 262k prompt tokens per episode against 2.4k to 15k completion tokens. Most calls are advance_day (about 90 of 140) at about 20k prompt tokens each.
- Qualitative alert, split decisions: repeated. warned-no-delay: r1 bought alternate 4 (net 12), r2 held (net 0). warned-delayed: r1 and r2 both bought only expedite 4 and both missed service (otif 0, penalties 12), whereas the scripted alternate_on_alert meets service at 24.
- Bare advance_day: repeated, 10 of 15 calls in each 10-day episode.
- Summary counting empty runs as feasible: code path unchanged (eval19_v3_run.py:373, counts verifier_feasible only; no `scored` column). Not triggered here because no run had zero actions, but a reader of the glm row alone cannot tell.
- multitier-cancel fixture losing runs: NOT repeated. Both repeats completed with calls cut once and twice, the fixture is still the one with the most length-cut calls (3 of 7, plus 2 in warned-no-delay).

## New or different findings

### 1. First-call truncation is a retry race, not a stop, but there is no margin
Evidence: five episodes lost 1 call each, two lost 2 consecutive calls (cut seq 2 and 3 in r2 warned-no-delay; seq 1 and 2 in r2 multitier). Each retry cost one full prompt (about 5k to 20k tokens, INR about 0.3 each).
Cause: src/supplychainworld/eval19.py:35 MAX_OUTPUT_TOKENS = 4096; nudge at llm_adapter.py:504; max_nudges=2 at :145. Truncation can also occur mid-episode (seq 2 and 3), not only on day 1, so the "larger cap for call 1 only" suggestion from the sarvam report is not enough.
Suggestion (new version beside old): length-aware nudge ("Your last reply was cut off before a tool call. Keep reasoning short and call one tool now"), larger cap or a cap that grows by 50 percent per nudge, and a distinct stop reason `truncated`. Record cut count per episode in the summary.

### 2. cancelled_order_value 320 without any agent cancel
Evidence: r2 multitier shows cancelled_order_value 320 with tools used commit_recovery/release_production/advance_day only; r1 on the same fixture shows 0. No refusal.
Cause: not determined from the episode JSON. Likely the fixture's tier cancel window closes, or an open expedite order (r2 bought expedite 8, r1 did not) gets cancelled by a world event. I did not read dynamic_v6.py rules for this. Needs a look before anyone reads cancelled_order_value as an agent choice.
Suggestion: add an event line to the view and to the checker output naming who cancelled and why (world event vs agent action), so the metric is attributable. Add a property test: cancelled_order_value > 0 implies a cancel action or a logged cancel event.

### 3. Cost and service are not separable by net_cost alone
Evidence: multitier r1 net cost 34 is below every scripted baseline (37 to 67) while carrying 22 penalties and 20 late unit-days; warned-delayed r1 net 28 is below maintain (30) and expedite (32) but above alternate (24), with otif 0.
Cause: checker reports net_cost that nets penalties in; otif is a separate metric (eval19 grade metrics).
Suggestion: in the next report format always print otif and penalties next to net_cost and rank on service first, to avoid reading a low net cost as success.

### 4. Cost per episode is dominated by resent prompts
Evidence: about 20k prompt tokens on 90 advance_day calls returning about 6 completion tokens; ledger shows INR 0.32 per such call.
Cause and suggestion: same as finding 3 of the sarvam report (llm_adapter.py:143 memory_window=8; observation block rebuilt each step). Rules once in the system prompt, state delta only, or an `advance_days` argument.

## Not found
No refusal of any category (budget, window, units, demand cap, scorecard), so no refusal text was exercised; do not read this as the texts being good. No leaks, no verifier or replay disagreement, no stock or budget violation, no tool-argument errors, no agent_errors, no 429 or 5xx, no cap or 402 stop.

## Top findings
1. Truncation at 4096 recurs (7 of 140 calls), twice consecutively; nudge does not say the reply was cut off and there is no margin beyond 2 nudges.
2. cancelled_order_value 320 appears without an agent cancel action (r2 multitier); attribution of the metric is unclear.
3. Warned-delayed: both repeats missed service with expedite-only buying; same qualitative-alert split as other models.
4. read_scorecard refusal and multitier episode loss did not repeat; rule-text gap still unverified.
5. Prompt resent each step (about 20k tokens, 90 bare advance_day calls); summary still lacks a `scored` column.
