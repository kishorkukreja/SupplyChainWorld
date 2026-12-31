# The run driver for the Pi bare check (issue #119)

The driver is `src/supplychainworld/harness_bare_run.py`, started by `scripts/harness_bare_run.py`. It is part of the plan's hashed code,
so the plan hash Kish approves covers it. It makes no model call itself and never writes the owner-go file or the price confirmation.
`plan_sha256` of this version: `95a6a003a0fc839e9a5dbc8a3574371c80ad45771e70962796cc0e767cc2782b`.

## What it does

1. **Launch checks first.** All launch checks must hold, or it stops with reason `gate` before it writes anything.
2. **Claim before any spend.** It writes `config/sarvam_run_claim.json` (run id, plan hash, epoch, status), commits it and pushes it to
   `origin/main` as a fast-forward. Only if that push succeeds may the first step run. A second container finds the claim, or loses the push
   race (the remote then has commits it lacks, so its push is refused), and stops with `claimed` or `push_failed`. This copy must BE the
   remote tip before it commits (so no unrelated local commit is published), a failing commit is an error, and after the push the claim,
   ledger, state and rows are read back from the remote and must equal the local files. A claim or file that cannot be listed or read on the
   remote is `remote_unreadable`, never "absent".
3. **One step at a time**, in the queue order of the plan: per model one probe, then its ten episodes.
   - Probe `pass`: the model's episodes run. `retry_translated` (OpenRouter only, no accepted action): one more probe with the text
     translator, and the episodes use it only if that probe passes. `exclude`: the model is skipped and nobody takes its place.
   - A Sarvam episode gets only what is left of the run allowance (`RunBudget.from_plan`, whose start is the ledger total the plan recorded,
     so a restart forgives nothing). It is refused when nothing is left or its requests could pass the run's request cap.
4. **After every episode** (not only Sarvam ones) it writes the row and the run state, commits them together with the ledger, and pushes.
   If the push fails, the ledger here is not an extension of the remote one (lowered or rewritten), the ledger total goes down, or the remote
   claim is no longer this run's, the run stops at once and no further episode starts. Any other error after a spend still pushes the
   state and leaves the claim `active`, so the run can be resumed. That includes an interrupt (Ctrl-C or a kill signal): the script turns
   SIGTERM into one. Only `state.json`, `rows.jsonl`, `result.json`, the claim and the ledger are ever committed from a run; nothing else
   in the run directory is. The read-back compares git blob hashes, so it compares bytes, not text.
5. **Stops.** An integrity problem (a scored episode infeasible or not replayable, a leak, an accepted zero or negative quantity) stops
   everything. More than 3 episodes lost to the harness stops everything. A free model that reports a non-zero cost, in a probe or an
   episode, even behind a Pi error, stops everything (read from the shim's own accounting). A model with 2 provider-stopped episodes in a
   row is set aside. A model set aside before the checkpoint is not checked against its estimate.
   After the first Sarvam model finishes, spending above 1.5 times its estimate pauses the run (`paused_checkpoint`).
6. **Resume** after a crash: `--resume RUN_ID --takeover`, from any container. A claim still marked `active` may belong to a container
   that is still running, so resuming it needs the owner's statement that the old container is gone (`--takeover`). Even then, a displaced
   container's episode in flight can finish and spend. Since 2026-12-31 one Sarvam episode has no money cap of its own (the owner removed the INR 10 limit); it ends at its
   request count (`episode_request_cap`), and each call's worst-case price is reserved before it is sent, so what nobody counts
   is at most that count times the worst-case price of one call per displaced container, and the project cap of INR 10000 in the ledger still holds for what is pushed. That spend is
   not counted anywhere if its container cannot push, so the INR 10000 total is a limit on what is counted, and real spend can be above it by up to
   one episode's request count times the worst-case price of one call (tens of INR; the INR 10 limit of an episode was removed on 2026-12-31) for each takeover or lost container. The ack for a checkpoint pause counts only for a run that is paused. It loads the pushed state and rows, skips steps that have a row and runs
   again a step that has none (its reserved spend is already in the ledger and counts). A paused run resumes only with `--ack-checkpoint`,
   the owner's decision. A stopped or finished run for this plan cannot be started again: that needs the owner and a new plan.
7. **End:** it applies the comparison rule fixed in the plan to the rows and pushes `result.json`.

## What it does not prevent (stated plainly)

- **Loss on a lost container is bounded, not zero.** The ledger reservation is written to the local file before each request, and pushed
  after each episode. A container lost during an episode loses that episode's lines. The loss is at most one episode, bounded by its request
  count (the INR 10 limit of an episode was removed on 2026-12-31). Several lost or displaced containers add up: each is at most one episode.
- **The claim only guards runs through this driver.** Someone running another script, or force-pushing, is not stopped by it. The old
  eval19 scripts can still call Sarvam outside this ledger (they are frozen).
- **The remote must stay quiet.** The driver pushes only fast-forwards to `main`. Any push to `main` by anyone else during the run makes the
  next push fail, and the run stops. That is safe but means the owner picks a quiet moment, and a stopped run is resumed with `--resume`.
- **A claim that is never released** (a driver killed after its last push) stays `active`. Resuming it by name is the way on; deleting it
  by hand is the owner's decision.
- **Git is the lock.** It is as reliable as one atomic ref update on one remote, no more.

## Tests

`tests/test_harness_bare_run.py`: the whole 66 steps on a real bare git remote with a fake episode function (ledger on the remote before every
step), two claimants including a race, push failure and a moved remote, crash and resume in a fresh clone, a restart that forgives nothing,
allowance exhaustion, checkpoint pause and ack, integrity, harness-loss and provider-stop stops, probe exclusion and the translated retry,
a property test over random crash points, and AST checks that the driver and script never name the go file or a gate-free transport.
No live call and no key are used.

## Run log

- Run `878b4e0c0956` (plan `614729fe…a984`) was stopped by the owner's session at about 15:28 UTC on 2026-12-30, during the short checks. The launch script named each episode's working folder after the fixture id and the model, Pi tells the model its working folder in every request, and the leak scan flagged every request. Recorded Sarvam spend was about INR 6.61 (ledger 160.43 to 167.04, including one interrupted probe at worst-case price). It counts toward the INR 10000 total but not toward the allowance of any later plan, which starts from the ledger total recorded in that plan (167.04 for the current plan).
- The probes still showed real tool calling with Pi bare: sarvam-105b 11 accepted actions, glm5.3-flash 8, nemotron 9, all completed. Ernie took no action: OpenRouter answered every request with HTTP 404 ("This model is unavailable for free"). Its free slug is gone from the public list, so the new plan drops it and adds `prime-intellect/intellect-4:free`.
- Fix (issue #125): neutral folder names `ep0001`..., a refusal in `run_episode` if the folder names the fixture, the model or a private marker, a test over the full real request through the launch script and driver, and removal of the stale claim file so a new run can start. Records of the stopped run stay under `evidence/harness-bare-check/runs/878b4e0c0956/`, unedited.
- Known and accepted by stock Pi, not changed here: Pi's system prompt carries a line naming the model (`<model>You are powered by the model ...`) and the working folder. The model's own name is therefore visible to it, as in any stock Pi session. The fix only removes what was ours: the fixture id, project words and provider names from the folder. If the owner wants the model name hidden too, that needs a change to what Pi sends and is a separate decision.
- The claim file for the stopped run was deleted rather than marked `stopped`; the run's own `state.json` still says `active`, and `--resume 878b4e0c0956` is refused under the new plan, which is intended. Before a new run, confirm no process of the old run is still alive.
- Run `3ed5391d2b8b` (plan `1f797458…dd08`, owner go on the card at 18:20 UTC 2026-12-30) set `prime-intellect/intellect-4:free` aside after its probe and its translated retry. The saved shim ledgers show every request answered HTTP 429 (one 200 in 14 requests), the shim stopped the model on "6 consecutive HTTP 429", and the model never produced a tool call. The record said `provider_stopped: false`, because the per-model breaker lives in the guard, not in the shim's provider stop, so the run scored a rate limit as "no tool calling". Issue #129 fixes the label (`provider_limited`, verdict `not_tested`), adds wait-and-retry before a model is set aside, and lists such models under `not_tested` in the result. The run itself was not changed while it ran: the live run's code is hashed into its plan, so the fix is a new plan version after the run ends.
- The driver of run `3ed5391d2b8b` died at 18:47 UTC when the session turn that had started it ended, and was resumed at 21:58 UTC with `--resume 3ed5391d2b8b --takeover` under the same plan and go (claim epoch 2). A background process does not outlive its session's turn, so a long run needs a session that stays on it.
