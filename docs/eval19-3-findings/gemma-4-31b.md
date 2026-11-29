# eval19-3 S01 v0.6 stress test: google/gemma-4-31b-it:free

Scope: findings about S01 (world, prompt, tools, refusals, checker) and the run harness, not about the model. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Software tests only: no model ability, generalization or training value is claimed.

Result in one line: the model was stopped by the script's own breaker after 2 of 10 episodes, both ended by HTTP 429 on the very first call. No model reply was ever received. Nothing about S01 behaviour with this model can be reported.

Run: `scripts/run_eval19_v3_model.py --model 'google/gemma-4-31b-it:free' --state <scratchpad>/eval19-3-state --live`, one session, not retried or resumed after the stop (instruction: do not retry past the breaker, do not swap models). OpenRouter free tier, USD 0 ceiling, id passed the `:free` check in llm_adapter. Langfuse trace exported 2 of 2. Nothing committed; no frozen file, plan or harness file touched. Credentials not printed.

## Per-episode table
Columns: status | feasible | replay | leaks | refused | calls (http) | length-cut | trace.

| episode | status | feas | replay | leaks | refused | calls | cut | trace |
|---|---|---|---|---|---|---|---|---|
| r1 sudden-5d | agent_error (rate_limited), 0 actions | yes | yes | none | 0 | 1 (0 recorded; requests_used 3) | 0 | yes |
| r1 warned-delayed-10d | agent_error (rate_limited), 0 actions | yes | yes | none | 0 | 1 (0 recorded; requests_used 3) | 0 | yes |
| other 8 (r1 x3, r2 x5) | not_run: "model stopped: 6 consecutive HTTP 429" | n/a | n/a | n/a | n/a | 0 | 0 | no |

Totals: episodes run 2, completed 0, scored 0 (both zero-action, not scored), feasible 2 (empty runs), replayed 2, leaks 0, agent_errors 2, traces 2, not_run 8. `stopped.json`: `"google/gemma-4-31b-it:free": "6 consecutive HTTP 429"`. Error text on both: "HTTP 429 after 2 retries: Provider returned error" (error_class rate_limited). No 403. No daily-limit wording, so this is a provider-side rate limit on the free route, not a confirmed daily cap.

## Checker metrics
None. No episode produced an action, so there is nothing to compare with evidence/s01-v06/comparison.json. Scripted baselines for these fixtures are unchanged and were not rerun.

## Questions asked of this run
- Does the model finish the opening call without truncation? NOT ANSWERED. Zero replies received, so no `finish_reason`, no completion tokens, no length-cut count.
- Refusals other than read_scorecard (budget, window, units, demand cap)? NOT ANSWERED. 0 actions, 0 refusals of any kind.
- Known findings (final-day read_scorecard refusal, 4096 cap truncation, full observation resent, bare advance_day, qualitative alert split): cannot be confirmed or denied for this model. No new evidence either way.

## New or different findings (all harness or reporting, none about the world)

### 1. A 429-stopped model is shown as feasible and replayed, with no marker in the summary
Evidence: `run_eval19_v3.py summary` row for gemma: `episodes 2, completed 0, feasible 2, replayed 2, leaks 0, not_run 8`. Both episode files have grade `verifier_feasible true`, `replay_reproduced true`, metrics null. The 8 not_run files are stubs with only a `not_run` string.
Cause: verifier correctly accepts an empty run (nothing violates a rule); summary row (eval19_v3_run.py:373 path, as in the deepseek report) has no `scored`, `agent_stopped` or `agent_errors` field, and `agent_error` runs are counted into `feasible`.
Suggestion (new version beside old, e.g. a v4 summary): add `scored`, `agent_errors`, `stopped_reason`, `model_calls`, `http_requests` columns; render a model with `scored 0` as "no data" rather than a feasible row. Test: summary over a state containing only agent_error and not_run files must print scored 0 and never feasible > scored.

### 2. Request accounting disagrees within one episode record
Evidence: each of the 2 episodes shows `requests_used 3` but telemetry `model_calls 1`, `http_requests 0`, `retries 0`, `calls[0].latency_ms null`, `usage_complete false`, `cost_usd "unknown"`. The failure message says "after 2 retries", so 3 HTTP attempts were made.
Cause: the failed call is recorded as one call with no http count, and retries are not copied into telemetry when the call errors (llm_adapter telemetry path for rate_limited errors). Ernie's report (finding 2) saw 429 backoffs counted as requests; here they are counted in `requests_used` but not in `http_requests` or `retries`.
Suggestion: on error, set `http_requests` to attempts made and `retries` to attempts minus 1, so `requests_used == http_requests` holds on every record. Property test: with a fake transport that returns 429 N times, `requests_used == http_requests == min(N, limit)` and `retries == http_requests - 1`.
Also: `cost_usd "unknown"` on an errored free-tier call is a string where other records have 0.0. Record 0.0 (no reply, no charge) or an explicit `no_usage_reported` flag so a USD 0 ceiling check does not have to special-case a string.

### 3. Breaker trips on the first call of a model, so the cost of a rate-limited model is 6 requests and 8 lost cells
Evidence: breaker counts 6 consecutive 429s (2 episodes x 3 attempts) and then writes `not_run` for all remaining 8 episodes. Session ran about 4 minutes. There is no record of how long the model had been limited or when to retry.
Cause: the breaker is a count, not time-aware, and the 429 body is only "Provider returned error", with no Retry-After captured. Plan and breaker design are frozen, so this is a note for a new runner version, not an edit.
Suggestion: in a v4 runner, store the 429 response headers (`retry-after`, `x-ratelimit-*`) and a `first_429_utc` in stopped.json, and distinguish "never got a reply" (nothing measured) from "stopped mid-run". Make the stub `not_run` reason carry the same fields so a later resume can decide whether to retry.

### 4. Not-run cells have no fixture identity in the summary
Evidence: stubs hold repeat, fixture_id, model and the string only; the summary counts `not_run 8` without saying which fixtures. For a 5-fixture grid this hides that the 3 hardest fixtures (warned, multitier) were never reached by either repeat.
Suggestion: list not_run cells by fixture and repeat in the summary so a coverage gap is visible per fixture, matching the CLAUDE.md rule that a criterion with no test is a gap, never a pass.

## Not found
No leak flags, no observation_leaks, no verifier or replay disagreement, no tool-argument errors, no refusal of any category, no 403, no non-`:free` id accepted, no cost above USD 0 (no reply, nothing billed as far as the record shows). Because no reply arrived, absence of findings here says nothing about the model or the world; the refusal texts for budget, window, units and demand cap remain untested by this model.

## Top findings
1. Model stopped after 2 of 10 episodes by 6 consecutive HTTP 429 (provider "Provider returned error"), first call each time; 0 replies, 0 actions, 0 scored. Opening-call truncation and refusals are unanswered.
2. Summary shows `feasible 2, replayed 2` for two empty error runs and `not_run 8` without fixture names; no `scored` field.
3. Telemetry on errored calls: `requests_used 3` vs `http_requests 0`, `retries 0`, `cost_usd "unknown"`; accounting identity broken.
4. Breaker and stub carry no retry-after or timestamp, so a later resume cannot tell whether to retry.

Suggested next step for whoever decides: rerun this model later through the same resumable command (state already holds 2 agent_error files and 8 stubs; those will need clearing by the operator before a resume, since the script treats them as done or stopped). Not done here because of the no-retry instruction.
