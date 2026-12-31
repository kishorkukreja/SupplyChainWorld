# Harbor trial on S01 (issue #90)

One S01 v0.7 case (`s07-warned-delayed-10d`) as a Harbor task. Harbor 0.32.0, local Docker, no model, no network, no cost.
Everything is synthetic and PROVISIONAL, needs practitioner value. Practitioner review: none (owner review only).

## What it shows

* **One folder is the task:** `harbor_tasks/s01-v07-warned-delayed/`. Harbor runs it in two containers. The world container
  holds the existing v0.7 simulator and runner plus the hidden scenario, root-only. The agent runs as user `agent` with no
  network and talks to the world only through the `scw` command. A separate verifier container holds the independent
  checker (`dynamic_verifier_v4` to `v7`, copied) and the hidden scenario; it gets the run record as files.
* **The verdict is the existing checker's.** `tests/check.py` calls `verify_run` and the leak scan. It never reads a pass
  flag from the record. Reward 1 means the run is complete and valid; it does not say the policy was good. Cost, penalties
  and service units are written beside it as separate numbers.
* **A scripted stand-in agent, not a model.** `solution/policy.py` expedites on the first alert and releases production
  daily. Run with `harbor run -p harbor_tasks/s01-v07-warned-delayed -a oracle -o <dir>`; `-a nop` does nothing.

## Result (2026-12-31, evidence in `evidence/harbor-s01-trial/`)

| Agent | Reward | Completed | Net cost | Penalties | Notes |
|---|---|---|---|---|---|
| scripted (oracle) | 1 | yes | 28 | 12 | container verdict equals the checker called from the repository; transcript replays exactly on a fresh world |
| nop (does nothing) | 0 | no | | | rejected as incomplete |

The agent probe (`oracle/probe.json`) found the scenario, world code, run record, `/tests` and `/proc/1/environ` all
unreadable (uid 1000), and an outside TCP connect refused.

**Correction found later the same day:** with only `network_mode = "no-network"` in `task.toml` the first version of this task
could still connect to 1.1.1.1:443 from inside the container (Harbor's egress sidecar did not stop it in this setup). The task now
also has `environment/docker-compose.yaml` with `network_mode: none`, and the probe records `outside_network`. The earlier
statement "no network" was therefore not true for the first runs; the evidence in this folder is from the fixed task.

## Keeping the copies honest

A Harbor task must be self-contained, so the world modules, checker modules and fixture are copies.
`python scripts/harbor_s01_build.py` writes them and `--check` fails when they differ from `src/` and `fixtures/`
(a test runs it).

## Tests (`tests/test_harbor_s01_trial.py`)

* Property: any single value change in the recorded world history, scorecard or what the agent was shown is rejected;
  truncated records are rejected.
* Fuzz: missing, non-JSON and arbitrary JSON records give reward 0 and never raise.
* End to end, only when `harbor` (or `SCW_HARBOR_BIN`) and Docker are present, otherwise reported as skipped: oracle and
  nop runs in real containers, the agent cannot read hidden files, a tampered record is rejected inside the verifier container.
* No page changed, so no browser test.

## What this does not show

Not tried: a model as the agent, the Pi harness inside the container, more than one scenario, hosted sandboxes
(Daytona, Modal, E2B: not approved, they cost money), GitHub Actions. CI does not run the container tests unless Harbor is
installed there; that is a separate decision (it adds a dependency). A root process inside the world container is trusted
to write the record; the checker still recomputes everything from the history.
