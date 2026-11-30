# S01 v0.7 traceability

Three changes to the S01 world and checker, built as new files beside v0.6 (nothing earlier was edited).
All business numbers are PROVISIONAL, needs practitioner value (they are the v0.6 numbers, unchanged).
Practitioner review so far: none for v0.7. Owner review is not independent review.

Files: `dynamic_v7.py`, `agent_runner_v7.py`, `dynamic_verifier_v7.py`, `dynamic_demo_v7.py`,
`fixtures/dynamic/v0.7/`, `scripts/generate_fixtures_v07.py`, `scripts/generate_hand_ledgers_v07.py`.

Test files (all in `tests/`): `test_dynamic_v7.py`, `test_s01_v7_property.py`, `test_s01_v7_fuzz.py`,
`test_s01_v7_quantity_property.py`, `test_s01_v7_observations_property.py`, `test_s01_v7_rules.py`,
`test_s01_v7_e2e.py`. Shared adapter: `tests/support/s01_v7.py`.

## Change 1: lateness-cost line next to the alert

Rule: for each open order the line shows the penalty per day late and the cap, computed only from rules the agent
can already see. It never says whether or for how long a delay will happen, and carries no hidden parameter.

| Criterion | Tests |
|---|---|
| Line equals the penalty rule on visible quantities, any generated state, every step | `test_s01_v7_property.LatenessLine.test_the_line_equals_the_penalty_rule_on_visible_quantities_at_every_step` (property) |
| Line never changes with the hidden delay before the firm notice | `LatenessLine.test_the_line_never_changes_with_the_hidden_delay_before_the_firm_notice` (property, outcome twins) |
| No outcome wording, no hidden parameter | `LatenessLine.test_the_line_carries_no_outcome_wording_and_no_hidden_parameter` (no-leak) |
| Line depends only on visible terms and rows | `LatenessLine.test_the_line_function_depends_only_on_the_visible_terms_and_rows` |
| Checker flags a wrong, missing or early line | `LatenessLine.test_the_checker_flags_a_wrong_missing_or_early_line`, `test_s01_v7_fuzz.LatenessLineFuzz` (junk, field mutations, structural damage) |
| Hand-worked line | `test_dynamic_v7.ExamplesTests.test_a_pinned_lateness_line_hand_worked` (example) |
| Sentence states it is arithmetic and not a forecast | `test_s01_v7_rules.StatedRules.test_the_lateness_sentence_says_it_is_arithmetic_and_never_a_forecast` |
| All 25 scripted episodes: every line correct, no leaks | `test_s01_v7_e2e.AllTwentyFiveEpisodes.test_no_observation_leaks_and_every_lateness_line_equals_the_penalty_rule` |

## Change 2: refuse zero (and any non-positive) quantity, recorded, replayable, checkable

Reason text: "quantity must be above zero". Non-integers keep the older reason.

| Criterion | Tests |
|---|---|
| Zero or negative always refused with the stated reason, state unchanged, no crash | `test_s01_v7_quantity_property.QuantityProperties.test_a_zero_or_negative_quantity_is_always_refused_with_the_stated_reason_and_changes_nothing` (property) |
| Honest refusal record passes the checker and replays | `QuantityProperties.test_the_honest_record_of_a_refusal_passes_the_checker_and_replays` |
| Record that accepted a non-positive quantity is rejected | `QuantityProperties.test_a_record_that_accepted_a_non_positive_quantity_is_rejected_by_the_checker` (mutation) |
| Positive quantities still judged by the older rules only | `QuantityProperties.test_a_positive_quantity_is_still_judged_by_the_older_rules_only` |
| Junk quantities through the tool interface | `QuantityFuzz` (fuzz), including the checker on junk in a recorded refusal |
| Reason is a stated rule that says what to do | `PinnedExamples.test_the_reason_is_a_stated_rule_that_tells_the_agent_what_to_do`, `test_s01_v7_rules.StatedRules` (source scan of every enforced reason) |
| v0.6 accepted zero, v0.7 checker would not pass that record | `PinnedExamples.test_the_v06_world_accepted_zero_and_the_v07_checker_would_not_pass_that_record` |
| Scripted baselines give the same metrics as v0.6 for all five fixtures | `test_dynamic_v7.BaselinesAreUnchanged.test_same_scorecard_state_and_history_kinds_as_v06_for_all_25_episodes` |
| Probes in the demo packet (zero and negative) | `test_s01_v7_e2e.AllTwentyFiveEpisodes.test_the_gates_pass_except_the_practitioner_review_gate`, `MockedModelAtTheEdge` |

## Change 3: changes-only observations

Rule: the first observation is full; later ones show only what changed, plus clock and the lateness line where
changed. Full state is rebuilt from the first view plus the changes. Transcript and replay stay exact.

| Criterion | Tests |
|---|---|
| Full state rebuilt from first view plus changes, any action sequence | `test_s01_v7_observations_property.ChangesOnlyObservations` (property, runner rebuild, checker rebuild and the real view agree at every step) |
| First full, later changes with consecutive steps, nothing unchanged repeated | `ChangesOnlyObservations.test_first_observation_full_then_only_deltas_with_consecutive_steps_and_no_unchanged_section` |
| Changes are much smaller than the full views | `ChangesOnlyObservations.test_the_changes_are_much_smaller_than_the_repeated_full_views`, `test_s01_v7_e2e.ToolOnlyAgent` |
| `read_state` returns the full current view and does not disturb the chain | `ChangesOnlyObservations.test_read_state_returns_the_complete_current_view_and_does_not_disturb_the_chain` |
| Replay reproduces state exactly; whole run passes the checker | `ChangesOnlyObservations.test_the_recorded_transcript_replays_exactly_and_the_whole_run_passes_the_checker`, `AllTwentyFiveEpisodes.test_every_episode_replays_exactly` |
| No hidden state in any observation or change; hidden-outcome twins identical before the notice | `ChangesOnlyObservations.test_no_observation_or_change_carries_hidden_state_and_outcome_twins_look_identical_before_the_notice` (no-leak), `MockedModelAtTheEdge.test_nothing_the_model_was_shown_names_the_hidden_outcome_before_the_notice` |
| Change format is exact and damaged changes are refused, never guessed | `DeltaFormat` (5 tests) |
| Checker rejects tampered observations, steps, state, clock, outcome, lateness line | `CheckerMutation` (4 tests) |
| Junk observations and junk transcripts never crash the checker and are never clean | `ObservationFuzz` (fuzz) |
| Missing, repeated or reordered observation refused by the agent-side tracker | `ObservationFuzz.test_the_tracker_refuses_a_missing_repeated_or_reordered_observation` |
| Text-only agent reconstructs the state | `ObservationFuzz.test_a_tool_only_agent_that_sees_text_only_still_reconstructs_the_state`, `ToolOnlyAgent` |
| Mocked model at the network edge, bad replies refused cleanly, run still verifies and replays | `test_s01_v7_e2e.MockedModelAtTheEdge` |

## Checker independence

`test_dynamic_v7.CheckerIsIndependent` keeps and extends the AST test: the v0.7 checker imports only
`copy.deepcopy` and the earlier checkers (v4, v5, v6), no simulator, runner or policy module. A simulator that
breaks a rule is caught, not trusted (`test_a_simulator_that_breaks_a_rule_is_caught_not_trusted`). The checker
rebuilds the observation views with its own code and compares them with a ledger it derives from the recorded
commands.

## Gaps (reported, not passing)

- No model-facing prompt builder for v0.7. The eval19 harness is frozen and bound to v0.6, so what a real model is
  shown in a v0.7 prompt is not tested. The mocked-model tests use a scripted function at the edge, not the
  `llm_adapter`.
- No browser tests: no page or report was changed.
- The checker verifies the static parts of the rules in rebuilt views, not the rate-card tables.
- Transcripts store both the full `view_before` and the shown `observation`, so stored transcripts are not smaller
  (the saving is in what the agent reads).
- No saved Hypothesis regression files exist for v0.7 (`v07_lateness`, `v07_quantity`, `v07_observations`), because
  no failing example survived as an unfixed bug. The loaders are wired and checked.
- No practitioner review of v0.7. Software tests prove the arithmetic and the checks, not that the line helps a
  model; no claim about model ability is made.

## Gaps found by mutation testing (stage 1, 2026-11-30)

These tests close behaviours that the mutation probe showed no test pinned (see `docs/reviews/2026-11-30-mutation-testing-stage1.md`). File: `tests/test_s01_v7_gaps_fuzz.py`. Each test fails when the matching one-line bug is planted in the source (checked by hand).

| Criterion | Tests |
|---|---|
| Checker names a wrong-day action event `event_day_mismatch` | `CheckerNamesTheDayMismatch` (property) |
| A delta naming an unknown section, or whose `changes` is not an object, is refused | `DeltaSections` (fuzz) |
| The per-day attempt limit is exact; attempt numbers have no gaps, also for an agent failure | `AttemptLimitAndNumbering` (property) |
