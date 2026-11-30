# eval19-5: six models on S01 v0.7, results against eval19-3

Date: 2026-11-30. Plan: `docs/eval19-v5-plan.md`, committed alone (`evidence/eval19-5/plan.json`) before any call. 6 models x 5 fixtures x 2 repeats = 60 episodes, run one model at a time, Langfuse tracing on. All business numbers are PROVISIONAL, needs practitioner value. Owner review only. Nothing here is a claim about model ability, generalization or training value. This run tests the scenario, not the models.

Raw output: `summary-output.txt`. Run records: `evidence/eval19-5/results/`.

## Result on the five models that ran in both runs (50 episodes)

| Count | Run 3 (v0.6) | This run (v0.7) | Verdict |
|---|---|---|---|
| C1 completed episodes | 40 | 49 | improved |
| C2 lost to the output cap | 10 | 1 (deepseek, `truncated`) | improved |
| C3 final-day `read_scorecard` refusals | 12 | 0 | improved |
| C4 split decisions (repeat pairs whose accepted actions differ) | at least 4, by hand | 11 of 24 pairs (five shared models) | reported, no threshold |
| C5 zero or negative quantity accepted | accepted | 0 | pass |
| Integrity gate (checker, replay, leak scan) | all verified | 0 failures | pass |

C4 is not comparable like for like: run 3 was counted by hand on fewer completed pairs. The lateness line did not remove split decisions. The summary tool's C4 block reports 14 of 29 because it also counts Flint (3 of 5 pairs), which has no run 3 baseline; the five shared models alone are 3/5 + 1/4 + 2/5 + 3/5 + 2/5 = 11 of 24, and the table uses that. The tool's C4 counting population is a harness issue to fix in a new version, not edited here.

## Per model

| Model | Completed | Cut replies | Final-day scorecard refusal episodes | Spend |
|---|---|---|---|---|
| sarvam-105b | 10 of 10 | 8 | 0 | INR 21.88 |
| baidu/ernie-5.5-flash-preview:free | 10 of 10 | 2 | 0 | USD 0 |
| glm5.3-flash | 10 of 10 | 8 | 0 | INR 22.53 |
| nvidia/nemotron-3-ultra-550b-a55b:free | 10 of 10 | 2 | 0 | USD 0 |
| deepseekv4.1-flash-1017 | 9 of 10 | 11 | 0 | INR 25.42 |
| recursive/flint-v1.0:free (new, no baseline) | 10 of 10 | 24 | 9 | USD 0 |

Sarvam total about INR 70 of the INR 10000 cap, priced from the 2026-11-23 table (not re-read before the run). OpenRouter USD 0.

## Open points

- Flint did not take the final-day text (9 episodes) and had 24 cut replies. Not tuned for; reported as it is.
- The deepseek loss shows a model can still spend the whole raised cap before a tool call.
- Split decisions remain (C4).
- Sarvam price table not re-read. Reasoning tokens in `completion_tokens` unchecked.
- Langfuse trace view past the 8-exchange window shows changes, not the rebased first message (private run files are exact).
- Unbuilt: `cancelled_by`, `advance_day` days argument (#84), checker label for runs with no attempt.
- Run operations: a first background launch died silently after 2 episodes, and a later one hit its time limit. Both resumed from saved records with no rerun of finished episodes.
- Training-use terms of every provider unchecked.
