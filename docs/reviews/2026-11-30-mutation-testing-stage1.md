# Mutation testing, stage 1 report

Date: 2026-11-30. Scope: a sample on the v0.7 world, checker and runner, plus the Sarvam adapter. No test was deleted. Raw results: `docs/reviews/mutation/*.json`. Tool: `scripts/mutation_probe.py` (report tool only, not part of the suite). All business numbers remain PROVISIONAL, needs practitioner value.

## What was done

A mutation is a small deliberate bug (flip a comparison, change a number, swap and/or, return nothing, change a text). A test "kills" it if the test fails. A mutant that no covering test kills "survives", which means the tests cannot see that bug.

The probe picks random lines that tests cover, mutates one at a time, runs only the test files that cover that line (one process per file, stop at the first failure) and records which files kill it. Hypothesis shrinking is switched off for these runs so a failure is detected quickly; the example set (`ci` profile, derandomized) is the same. Fixed seed 1. A check with an unchanged but reformatted file found no test that reacts to formatting only.

mutmut and cosmic-ray were tried or considered and do not fit: they copy or rewrite the package, and these tests import `support`, start subprocesses with `PYTHONPATH=src` and read committed evidence.

## Scores (sample, not full)

| Module | Mutable sites | Sampled | Killed | Survived | Score |
|---|---|---|---|---|---|
| `dynamic_v7.py` (world) | 136 | 50 | 49 | 1 | 98% |
| `agent_runner_v7.py` (runner) | 431 | 60 | 50 | 10 | 83% |
| `dynamic_verifier_v7.py` (checker) | 1004 | 60 | 47 | 13 | 78% |
| `sarvam_adapter.py` (adapter) | 246 | 40 | 32 | 8 | 80% |

About 85% of the survivors are changes to message or label text (error wording, field names used only in text). Tests do not pin wording on purpose in most places, so these are low value. The survivors that matter:

| Where | Change that survived | Why it matters | Suggested test |
|---|---|---|---|
| `dynamic_v7.py:85` | `quantity - delivered - cancelled` with a minus turned into a plus | Lateness line shown to the agent is wrong once part of an order is delivered or cancelled | Property: lateness line equals the rule on states with nonzero delivered and cancelled |
| `dynamic_verifier_v7.py:147` | `day != ledger day` flipped | Checker does not catch an event recorded on the wrong day (the `event_day_mismatch` rule) | Mutation-style test: shift one event day in a valid run, checker must reject |
| `sarvam_adapter.py:195` | `prompt_chars / CHARS_PER_TOKEN_WORST` turned into a product | Over-limit detection on prompt tokens for the spend cap is untested | Property: provider reports more prompt tokens than allowed, spend is flagged `usage_exceeds_request_limits` |
| `sarvam_adapter.py:132` | `record()` returns nothing | Return value of a spend record not checked | Example test |
| `agent_runner_v7.py:172` | `set(changes) - allowed` and/or swapped | A delta naming a wrong section may be accepted | Fuzz case on delta sections |
| `agent_runner_v7.py:244,285` | per-day attempt counter and attempt sequence arithmetic | Attempt limits and numbering | Property on attempt counts |

The checker and the Sarvam cap are sensitive areas, so these three gaps are worth closing before any test is cut. I have not written the new tests; that is a separate PR.

## Corrections after checking each survivor by hand (stage 2)

- **Lateness line (`dynamic_v7.py:85`)**: not a real gap. The change that survived affects `cancelled`, which is always 0 on an open order, so no test could see it.
- **Sarvam over-limit (`sarvam_adapter.py:195`)**: not a real gap. `CHARS_PER_TOKEN_WORST` is 1.0, so dividing or multiplying by it gives the same number. The over-limit path itself is already tested in `test_sarvam_property.py`.
- **Checker day mismatch, delta sections, attempt limit and numbering**: real gaps, now closed by `tests/test_s01_v7_gaps_fuzz.py` (each test fails when its one-line bug is planted).
- The stage 1 scores above were measured before the probe fixes (setup errors counted as survivors, shrinking not fully off), so they are lower bounds. They were not re-measured: the older-version sweep and cut list were dropped at Kish's request, and no tests are proposed for removal.

## Which test files kill mutants (sample)

Counts are "mutants this file killed / mutants this file was run on". Only files that cover the mutated line are run.

| File | Killed / run |
|---|---|
| `test_s01_v7_observations_property.py` | 128 / 152 |
| `test_eval19_v5.py` | 119 / 179 |
| `test_s01_v7_property.py` | 96 / 118 |
| `test_s01_v7_e2e.py` | 66 / 153 |
| `test_s01_v7_quantity_property.py` | 59 / 108 |
| `test_s01_v7_fuzz.py` | 30 / 37 |
| `test_tracing_v2.py` | 29 / 129 |
| `test_sarvam_property.py` | 21 / 34 |
| `test_dynamic_v7.py` (examples) | 17 / 105 |
| `test_eval19_v5_run_e2e.py` | 17 / 172 |
| `test_sarvam_fuzz.py` | 16 / 32 |
| `test_s01_v7_rules.py` | 16 / 30 |
| `test_sarvam_e2e.py` | 14 / 34 |
| `test_eval19_v3_run_e2e.py` | 12 / 34 |
| `test_eval19_v5_run_fuzz.py` | 12 / 170 |
| `test_llm_adapter_v2.py` | 11 / 32 |
| `test_eval19_v3_summary_v2.py` | 10 / 32 |
| `test_eval19_v3_model.py`, `test_eval19_v3_run_fuzz.py` | 6 / 32 each |
| `test_eval19_v5_run_property.py` | 0 / 1 |

A low ratio does not mean a weak test. Many of these files cover a module only incidentally (for example the eval run files import the world but check run bookkeeping), so a mutant in the world is not their job. The one file with 0 kills was run on a single mutant, which is not evidence.

## Proposed cuts

Honest answer: this sample supports **no deletions yet**.

1. Every file that covers the v0.7 core killed something, and the property, fuzz and e2e files are the ones doing most of the killing. The example file `test_dynamic_v7.py` also killed 17, so examples are not dead weight here.
2. Redundancy between tests (two tests killing exactly the same mutants) needs a per-test kill matrix across all modules. This sample only has a per-file view.
3. The older versions (v1 to v6 worlds, checkers, runners, static v1.1/v1.2) were not measured. That is where duplicated per-version tests most likely sit (`test_s01_versions_property.py` 56s and `test_s01_versions_fuzz.py` 70s of worker time, about a fifth of the suite). Per CLAUDE.md old versions and evidence stay, so a cut there means retiring a test, not editing the version, and needs your go.
4. Kept whatever the score: the verifier-independence AST test, every no-leak test, and any test that is the only one mapped to an acceptance criterion in the scenario map.

Time saved so far comes from running in parallel, not from cutting: the same 1298 tests plus 12 skips take 540s on one process and 151s with `pytest -n 4 --dist loadfile` on this 4-core machine. GitHub's runner time is not measured yet; the PR run will show it. Slowest single tests (worker seconds): `test_tracing_property` private-string plan check 10.8, `test_s01_versions_e2e` all fixtures and policies 8.0, the eval19 v3/v5 `FullRun` setups 7+ each, `test_sarvam_e2e` all scenarios 7.3.

## Not covered by this sample

Only 4 modules, 40 to 60 mutants each, random lines, one seed. Scores are estimates with wide error, not exact. Equivalent mutants (changes that do not alter behavior) are not removed, so true scores are a bit higher. Browser tests do not touch these modules and were not scored. Nothing here shows model ability or training value.

## Decision needed before stage 2

Stage 2 options, in order of my preference:
- A. Write the three missing tests above (checker day mismatch, lateness with deliveries, Sarvam over-limit), then measure the older versions with a per-test kill matrix and propose cuts with traceability impact.
- B. Skip to cuts on the older versions only.
- C. Stop here: keep all tests, keep the pytest speed-up.
