# Unseen validation cases for S01 (supplier delay, world v0.9)

Status: machinery built and tested on throwaway cases. The real set does not exist yet (it waits on a storage decision by the owner). All business numbers are PROVISIONAL, needs practitioner value. Not reviewed by a practitioner.

## Why

The five public S01 cases are the ones the harness is built and tuned on. Scores on them say little about whether a harness change generalises, and one of them (`s09-alt-cheaper-10d`) cannot be won at all. Two things follow.

1. A winnable replacement for that case, added beside it and public: `fixtures/dynamic/v0.9-replacement/cases.json` (`s09-alt-cheaper-winnable-10d`, made by `scripts/generate_replacement_case_v09.py`). It differs from the old case only in the alternate supplier lead time (a lot bought on day 1 arrives on day 2), so the same lesson holds (the alternate supplier is the cheaper right answer, expediting is too late) and the order can be met. The old case and its files are not edited. It lives outside `fixtures/dynamic/v0.9/` on purpose: the benchmark plan binds every file in that folder by hash, so a new file there would change a committed, hashed plan.
2. A set of unseen validation cases that nobody building the harness sees. Only `src/supplychainworld/unseen_cases_v9.py` (the generator and the checks), `scripts/build_unseen_cases.py` and a throwaway test spec are public. The real spec, the seed, the cases and the answer key are private.

## What every unseen case must prove (all without a model)

| Check | How it is shown |
|---|---|
| Winnable | Exhaustive search over every purchase plan finds one that meets every order on time within budget; the plan is then played through the real runner, checked by the independent v0.9 checker and replayed. |
| Room to improve | At least 3 different numbers of on-time orders are reachable, so a better decision can score higher than a worse one. |
| Not trivial | None of six simple strategies meets every order: the five scripted policies of the repository and a buyer that acts on the firm notice. |
| A different kind | The structure and the shape of the best plan differ from all public cases (`kind_signature`), not only the numbers. |
| No leak | The views an agent sees while playing the best plan pass the checker's leak scan; the scenario label is the opaque hash. |

"Best" means most orders on time, then lowest net cost. The search always produces the daily maximum (it never lowers orders met on time) and searches over purchases. A fast copy of the rules does the searching; a differential property test proves it scores like the real kernel, and every accepted case is replayed on the real kernel.

## Rules for the private set

- Nothing about the cases (contents, descriptions, answers, spec, seed) goes into the repository, a pull request, the shared project folder, project memory or a message to another thread.
- Reportable: counts, that each case is winnable, and the keyed fingerprint printed by `build_unseen_cases.py`. The fingerprint is an HMAC with the seed, so it cannot be guessed or checked without the seed.
- No model sees these cases until the validation run, and they are never sent to a provider outside the run that is planned and costed for it. Provider terms for the NVIDIA trial forbid distributing outputs, so runs that use those models must keep transcripts private.
- The real spec is a JSON file kept outside the repository; the seed is an environment variable, never a command line argument.
- Gitignore is a convenience, not access control (spec.md). The repository is public and every thread in the project can read the shared folder and project memory.

## Where the real set can live (owner decision needed)

The build machine's disk is temporary, and environment variables are readable by every session that uses the same environment. Decided by the owner (2026-01-01 card): a separate cloud environment used only by the validation runner, holding ONE variable, `SCW_UNSEEN_SEED`, entered by the owner in the environment settings (a random string of 16 or more characters, never pasted into chat). With `--spec-from-seed` the spec is drawn from the seed too (`random_spec`), so no spec has to be written down or passed on and nobody building the harness, or building this code, sees the cases. The set is rebuilt on demand, gives the same fingerprint, and nothing is stored. The owner keeps an offline copy of the seed and spec, because losing the seed loses the set. See `docs/acceptance/s01-unseen-cases-traceability.md` for tests and gaps.

## Commands

```
# throwaway demo, test material only
SCW_TEST_SEED='any-16-plus-character-string' python scripts/build_unseen_cases.py build --demo --seed-env SCW_TEST_SEED --out /tmp/throwaway/set
# real set (private spec and output outside the repository)
SCW_UNSEEN_SEED=... python scripts/build_unseen_cases.py build --spec-from-seed --seed-env SCW_UNSEEN_SEED --out /private/set
SCW_UNSEEN_SEED=... python scripts/build_unseen_cases.py verify --seed-env SCW_UNSEEN_SEED --out /private/set
```

## Private runner (`scripts/harbor_private_run.py`)

Plays the private cases through Harbor with a stand-in model and writes only an aggregate (orders met and mean net cost per profile, counts, the set fingerprint). It refuses to start unless `SCW_LANGFUSE` is exactly `0`, no `LANGFUSE_*` variable is set and `tracing.tracing_client` returns None (`unseen_run_v9.assert_tracing_off`). Each trial is built in a fresh 0700 folder outside the repository and the shared project folder, which is deleted afterwards; the trial's own logs stay inside that folder and the container. Live models are not enabled: a live run needs its own costed plan and the owner's go, and only models whose terms allow it (Sarvam; not the NVIDIA trial). Profiles: `pi_bare_v9` now; `onestep_v9`, `helpers_v9`, `planned_v9`, `full_v5_v9` when they exist in code. The Docker daemon's own log on the host (for example /tmp/dockerd.log) records each case id (an opaque hash, no content) in network and container names while a trial runs, so run in a throwaway container host or clear that log afterwards. Docker leaves built images on its host; the sealed session's container is the boundary.
