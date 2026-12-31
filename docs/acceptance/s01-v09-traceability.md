# S01 v0.9 traceability

Four changes to the S01 world, runner and checker, built as new files beside v0.7 and the v0.8 tool contract (nothing
earlier was edited). The number is 9 on purpose: `world_mcp_v8` and `agent_runner_v8` are the harness tool contract v0.8
on the v0.7 kernel, so an S01 world named "v8" would be confused with them.
All business numbers are PROVISIONAL, needs practitioner value (they are the v0.7 numbers, unchanged).
Practitioner review so far: none for v0.9. Owner review is not independent review.

Files: `dynamic_v9.py`, `agent_runner_v9.py`, `dynamic_verifier_v9.py`, `fixtures/dynamic/v0.9/`,
`scripts/generate_fixtures_v09.py`, `scripts/generate_hand_ledgers_v09.py`.
Tests (in `tests/`): `test_dynamic_v9.py`, `test_s01_v9_property.py`, `test_s01_v9_fuzz.py`, `test_s01_v9_rules.py`,
`test_s01_v9_e2e.py`. Shared adapter: `tests/support/s01_v9.py` (runs the generic suites on v0.9).

## #85 Worked example per penalty type (S01.3)

| Criterion | Tests |
|---|---|
| One example each for percent_of_value, fixed_per_unit, per_unit_per_day, plus the cap and cancellation, in the rules the agent sees | `test_s01_v9_rules.WorkedExamplesAreStated`, `WorkedExamples.test_every_view_carries_every_example...` (property) |
| The example arithmetic equals the world's own penalty rule | `test_dynamic_v9.PinnedWorkedExamples` (hand-worked, 13.875 rounds to 13, 120 once, 80 a day, 500 cap, day 7) |
| Every penalty type used by a fixture has an example | `WorkedExamplesAreStated.test_every_penalty_type_in_the_fixtures_has_an_example` |
| Examples use made-up numbers and say so; no hidden parameter, no outcome wording | `WorkedExamplesAreStated.test_every_example_says...`, `StatedRules.test_the_stated_rules_and_conventions_never_name_an_outcome_class...`, property no-leak |
| Hidden-outcome twins look identical before the firm notice | `test_s01_v9_e2e.AgentThroughJsonText.test_hidden_outcome_twins...` |
| Every refusal reason maps to a stated rule (source scan) | `StatedRules.test_every_enforced_reason_maps_to_a_rule_in_the_v09_table` |
| Budget, window, units and demand-cap refusals triggered by scripted bad actions, each with a stated rule | `RefusalTextsAreTriggeredByScriptedBadActions` (4 tests) |
| Checker flags a missing or altered statement | `WorkedExamples.test_the_checker_flags_a_missing_or_altered_statement` (property), `JunkTables` (fuzz) |
| Whether a real model reads the rules correctly | NOT tested here, by design: no model call. Gap, reported as such. |

## #84 `cancelled_by` per order

| Criterion | Tests |
|---|---|
| `cancelled_by` is `world_rule` exactly when units were cancelled, else null, at every step of any run | `CancelledBy.test_every_row_says_world_rule_exactly_when_units_were_cancelled` (property) |
| A row that blames the agent or hides the cancellation is flagged | `CancelledBy.test_the_checker_flags_a_row_that_blames_the_agent...` (mutation) |
| The multitier scenario shows the stated cause | `test_s01_v9_e2e.test_the_multitier_scenario_shows_a_world_cancellation...` |

## #84 `days` argument on `advance_day`

| Criterion | Tests |
|---|---|
| `days: n` equals that many single advances (same state, same history) and stops early only when the episode ends or a new signal or notice is shown | `DaysArgument.test_days_n_equals_that_many_single_advances...` (property) |
| Runs with days replay exactly and pass the checker | `DaysArgument.test_runs_with_days_replay_and_pass_the_checker` (property), `test_s01_v9_e2e.AgentThroughJsonText` |
| A wrong `days_advanced` in the record is flagged | `DaysArgument.test_a_wrong_days_advanced_in_the_record_is_flagged`, `JunkDays` (fuzz) |
| Bad `days` (zero, negative, bool, float, text, list) is refused with a stated reason and changes nothing | `DaysArgument.test_a_bad_days_value...`, `JunkDays` (fuzz), `StatedRules.test_the_days_reason_names_the_rule...` |
| An advance after the end is refused, never a silent no-op | `DaysArgument.test_days_n_equals...` (after-the-end branch), generic `Properties_v09` |

## #87 Checker verifies the rate-card tables

| Criterion | Tests |
|---|---|
| Every cell of both rate cards, the budget left and today's offer are compared with the scenario | `RateCardTables` (property, mutation) |
| A wrong, missing, extra or reordered value is flagged | `RateCardTables.test_a_wrong_missing_extra_or_reordered_cell...`, `test_a_wrong_offer_for_today...` |
| Junk tables never crash the checker and are never clean | `JunkTables` (fuzz) |
| Every valid scripted and generated run is still accepted | `RateCardTables.test_honest_runs_never_trip_the_table_check`, `AllTwentyFiveEpisodes` (e2e), `VerifierMutation_v09` (generic) |
| The checker imports no simulator code | `test_dynamic_v9.CheckerIsIndependent` (AST, source scan, import-time scan) |
| A simulator that breaks a rule is caught, not trusted | `CheckerIsIndependent.test_a_simulator_that_breaks_a_rule...` |

## Unchanged results

| Criterion | Tests |
|---|---|
| Scripted baselines give the same scorecard as v0.7 for all 25 episodes, and match the hand-worked ledgers | `test_dynamic_v9.BaselinesAreUnchanged` |
| Fixtures and hand ledgers equal their generators' output; generators import no project code | `test_dynamic_v9.FixtureTests` |
| Conservation, no negative stock, budget, one release a day, replay, mutated histories rejected | `Properties_v09`, `VerifierMutation_v09` (generic suites) |

## Gaps (reported, not passing)

- No model-facing prompt builder for v0.9 in the frozen eval19 harness; the Pi harness (`world_mcp_v8`) still wraps the v0.7
  kernel and must be pointed at the v0.9 kernel and runner (harness thread). Until then no model has seen the v0.9 text.
- Whether a model reads the worked examples correctly is untested (needs a model run, not allowed now).
- No browser tests: no page or report was changed. The readable run record (#86) is separate and will have them.
- The `days` stop rule watches signals and notices only. A lot arrival or a closing offer window does not stop a multi-day
  advance; this is stated to the agent in `advance_days`.
