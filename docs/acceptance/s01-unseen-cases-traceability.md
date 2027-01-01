# Traceability: unseen validation cases and the winnable replacement case (S01 v0.9)

All tests are in `tests/test_unseen_cases_v9.py`. A criterion with no test is a gap. No browser test: no page changed. No model was called. All numbers PROVISIONAL, needs practitioner value.

| # | Acceptance criterion | Tests | Kind |
|---|---|---|---|
| 1 | The search scores any legal plan exactly as the real kernel does | `FastCopyAgreesWithTheRealKernel` (random scenarios and random plans, runner vs search) and the public-case sample | property |
| 2 | The search is optimal: no scripted policy on the real kernel beats it | `SearchIsOptimal.test_no_scripted_policy_beats_the_best_found` | property |
| 3 | Every plan the search reports is legal and scores what it claims | `SearchIsOptimal.test_every_reported_plan_is_legal_and_scores_what_is_claimed` | property |
| 4 | An accepted case is winnable, has at least 3 reachable levels, beats every simple strategy, is a new kind, has an opaque label and its best plan passes runner, checker, replay and leak scan | `GeneratedSetProperties.test_every_accepted_case_meets_every_acceptance_check` | property/e2e |
| 5 | Same spec and seed give the same set; another seed a different one | `GeneratedSetProperties.test_same_spec_and_seed...` | property |
| 6 | The fingerprint is keyed, order-free and changes with any change to the set | `GeneratedSetProperties.test_the_fingerprint_is_keyed...` | property |
| 7 | The kind signature ignores numbers and the hidden outcome | `GeneratedSetProperties.test_kind_signature_ignores...` | property |
| 8 | Malformed specs, scenarios, seeds, extreme values and oversize searches are refused cleanly, state untouched | `Fuzz` (garbage and one-field mutations, extremes, search limit, weak seed, impossible spec, tampered plan) | fuzz |
| 9 | Build, store privately (0600/0700, outside the repo), verify by fingerprint, replay end to end; stdout and stderr carry no case content; the repository tree is unchanged; a second build is refused | `PrivateStoreAndCli.test_end_to_end...` | e2e |
| 10 | The CLI and the store refuse a path inside the repository, a missing or short seed, a missing spec and traversal keys | `PrivateStoreAndCli` (two tests) | fuzz/e2e |
| 11 | The public report holds only counts and the fingerprint; agent views do not leak case ids, keys or hidden fields | `PublicReportLeaksNothing` | e2e (no-leak) |
| 12 | The checker stays independent of the search and generator | `VerifierStaysIndependent` (AST) | structural |
| 13 | The old case cannot be won and is unchanged; the replacement is generated, differs only in alternate lead time, is winnable through the real entry points and still separates good from bad decisions | `ReplacementCase` | example (pinned) |

## Gaps, stated plainly

- The real set does not exist yet, so nothing is proven about it. Its count, winnability and fingerprint will be reported when it is built.
- "Different kind" is a structural signature plus the shape of the best plan. It is a conservative filter, not a proof of independence (see `docs/lineage.md`). The real spec's diversity has not been reviewed by a practitioner.
- The search always produces the daily maximum. This cannot lower orders met on time. In the rare case of a penalty already at its cap it can miss a slightly lower net cost from holding stock for salvage, so the reported best cost is the best with daily-maximum production. Orders met are exact.
- Simple strategies are the six in the battery. A cleverer hand-written strategy may meet every order; the claim is only that these six do not.
- The keyed fingerprint proves the same set was rebuilt. It does not prove nobody copied the set.

## Private runner (`tests/test_unseen_run_v9.py`)

| # | Criterion | Tests | Kind |
|---|---|---|---|
| 14 | Starts only with SCW_LANGFUSE exactly 0 and no LANGFUSE_* variable; unset is refused | `TracingGuard` (all generated environments) | property |
| 15 | Aggregate equals an independent count; carries no case text; raising or lying trials count as unscored zero with their text dropped | `Aggregation` | property/fuzz |
| 16 | Output folders inside the repo, in the shared project folder or open to others are refused; unknown aggregate keys refused | `Aggregation.test_write_aggregate...` | fuzz |
| 17 | Whole run: counts only on stdout, aggregate only on disk, work folder deleted, refusal when tracing could send, store or output in the repo refused | `EndToEnd` | e2e |

Gaps: the real Harbor trial (`harbor_trial`) needs Docker and was not run here; the Harbor thread's rehearsal must cover it with made-up cases. Profiles beyond `pi_bare_v9` do not exist in code yet. Docker images built on the host are not removed by this script.
