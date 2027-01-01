# Stock Pi inside Harbor on S01

Epic #90 and #70. Harbor 0.32.0, local Docker. No live model call was made: the model is a scripted stand-in behind the real model shim. All numbers PROVISIONAL, needs practitioner value. Practitioner review: none (owner review only). Nothing here says anything about model ability.

## What runs where

| Where | What | Who can read it |
|---|---|---|
| Host | the real model shim (`harness_model_shim`): keys, free-only OpenRouter guard, Sarvam INR cap and ledger, request cap | the host only |
| Container, root only | world daemon (`world_mcp_checked` over a unix socket), simulator, hidden fixtures, the world's own record (`episode.json`) | root |
| Container, user `agent` | stock Pi 1.12.0 (from the committed lockfile), the Pi runner, a pipe to the world socket, a loopback relay to the model socket | the agent |
| Separate verifier container | the independent checker (`dynamic_verifier_v4` to `v7`, copied), the one hidden fixture, `check.py` | the verifier |

## The model route (the open design question, settled with the stand-in)

The container gets Docker's own `network_mode: none`, so it has no network device. Its only way out is a folder mounted from the host that holds one unix socket. A bridge on the host connects that socket to the shim's loopback port, and a relay in the container exposes the socket as `127.0.0.1:PORT` for Pi. The shim checks the Host header, so the port is the same on both sides. Keys, money rules and the request cap therefore stay on the host in the existing code. A live model later changes only the transport behind the shim, which needs Kish's go and a committed plan.

## Finding: Harbor's `no-network` setting alone did not block outside connections

A probe from inside the container (as the agent user) connected to 1.1.1.1:443 with `network_mode = "no-network"` in `task.toml`. Both task folders now also set `network_mode: none` in their own compose file, and the same probe is refused (`outside_network` is `OSError` in the recorded runs). The first trial task (`docs/harbor-trial.md`) had the same gap and is fixed the same way.

## Result with the stand-in model (evidence in `evidence/harbor-pi-s01/`)

Played fixture `s07-warned-delayed-10d`; three more fixtures ran in earlier iterations (sudden-5d, multitier-cancel-10d, and the first delayed run). Real Pi, 22 model requests through the host shim at USD 0 ceiling, none refused. Verifier reward 1 (complete and valid), net cost 28, penalties 12, the same numbers as the plain CLI trial with the same calls. The idle stand-in (no calls) is rejected as incomplete (reward 0). The agent user was refused every hidden path and had no outside route. The model-side key appears in no file.

## Generated tasks, and the world version as a setting

`python scripts/harbor_pi_build.py --out DIR` writes one task per S01 fixture from the template in `harbor_tasks/pi-s01/` and the sources in `src/`. Generated tasks are not committed: they are rebuilt every time, so a copy cannot be stale. The world and checker version is a row in `WORLD_VERSIONS` (`--world-version`, now only `v07`); a later `v08` is a new row naming its world entry module, checker module and fixture file. Pi's packages are installed from the lockfile into a cache folder (`npm ci --ignore-scripts`) and copied in, so the image build needs no network for npm.

## Run one

```
python scripts/harbor_pi_build.py --out /tmp/tasks --fixture s07-warned-delayed-10d
mkdir -p /tmp/sock && chmod 777 /tmp/sock
cd /tmp/tasks/pi-s07-warned-delayed-10d
SCW_REPO_ROOT=<repo> SCW_SOCKET_DIR=/tmp/sock PYTHONPATH=$PWD:<repo>/src harbor run -p . --agent pi_harness_agent:PiHarnessAgent -o /tmp/jobs
```
`SCW_STANDIN=idle` makes the stand-in do nothing.

## All five cases in one command

`python scripts/harbor_pi_run_all.py --out DIR [--harbor PATH] [--standin play|idle]` builds the tasks, runs the cases strictly one after another
(one live run at a time), and writes `summary.json` and `summary.md`: reward, completed, violations, the separate metrics, whether the
agent was sealed (every hidden path refused and no outside route), and the shim's request and refusal counts. A case with no verdict is
listed as "no verdict" and makes the exit code non-zero. The first full pass found a real bug: one run in about thirty failed because the
random model token started with `-` and argparse read `--token -abc` as a missing value. The command now passes `--token=VALUE`, with a test.

## Harness profiles in the container (full_v1 is the default)

The build takes `--profile` (`pi_bare` or `full_v1`, default `full_v1`, from `harness_profiles`). The container runs the world server the
profile asks for, with exactly the profile's arguments: the root daemon starts that server as one child process (for `full_v1` the hooks
server with before, after, day-end and error hooks and the calculators; for `pi_bare` the plain v0.7 server) and bridges the socket to it.
The agent side runs `harness_managed_episode.run_agent` (the manager, start plan and skill notes) with Pi's world connection pointed at the
relay. The server's arguments ride after the relay path so Pi's own check that the config hash describes the server that was run still applies;
the agent's copy names the case by an opaque alias (`case-xxxxxxxx`), because case names like "warned-delayed" describe the scenario.
A test checks that the container's arguments equal the profile's and that the agent copy differs only by that alias.

Results with the stand-in model, `evidence/harbor-pi-full-v1/` (PROVISIONAL numbers): all five cases run valid, sealed (no hidden path
readable, no outside route), nothing refused by the shim; net cost and penalties equal the earlier bare runs, because the stand-in plays a fixed
script and ignores observations. The idle stand-in is rejected (reward 0). **This shows the full harness runs sealed inside Harbor and is
graded by the independent checker. It does not show the parts help:** the scripted model finishes the episode in its first turn, so the
manager asked no decision questions in those runs; the manager and hooks are tested with real Pi in `test_harness_profiles.py`.

## Entry point for the benchmark runner

`scripts/harbor_pi_episode.py`: `run_episode(fixture_id, profile, model_id, port, token, out, timeout_sec=1200, world_version='v07')`.
The caller owns the model route: it starts the real `ShimServer` on `127.0.0.1:port` with its own plan, ledger and request log and passes the
shim token (the host agent then only bridges the container to that port: `SCW_SHIM_TOKEN`, `SCW_MODEL_ID`, `SCW_TIMEOUT_SEC`). It returns
reward, completed, violations, the five metrics, `sealed`, `episode_json` (the world's own record, for replay) and `driver_stop`. No key or
ledger is read or written by this code. A test runs it end to end with a caller-owned shim and a stand-in edge.

## Does every part fire inside the container? (the covering stand-in)

`SCW_STANDIN=cover` (or `--standin cover`) is a scripted model that takes many turns and reacts to what the harness sends: it writes the plan when asked,
and on each manager decision makes that decision's calls: a read, the two calculators, a purchase and a release that the before-hook must block (above
the offer's unit limit, above capacity), then the real purchase and release, then advances the day. `scripts/harbor_pi_coverage.py` then reads the run's own
records, not what the stand-in meant to do: decisions asked (manager), a plan written and shown in later prompts, skill notes in prompts, after and day-end hook events,
the before-hook's blocked file, and calculator answers. The host keeps only counts of what was in prompts (`prompts_seen.json`), never text.
Result (`evidence/harbor-pi-full-v1/cover/` for v0.7 and `evidence/harbor-pi-full-v1-v9/cover/` for v0.9, all ten cases): **every part fired in every case**, the run is
still valid and sealed. The error hook is the one part not exercised: it fires only when the world raises an internal error, which no tool call can cause; it
keeps its own tests in `test_harness_hooks`. The adviser and what-if tools are not built yet; when they are added to a profile, add their evidence to the coverage report.
A stand-in that always makes the same calls shows the parts run, not that a model uses them well.

## World version v0.9

`WORLD_VERSIONS['v09']` is a row: session class for the first observation (`world_mcp_v9.WorldSessionV9`), checker module `dynamic_verifier_v9`,
fixtures `fixtures/dynamic/v0.9/scenarios.json`, and the profiles that belong to it (`full_v1_v9` default, `pi_bare_v9`). The world server comes from the profile
(`world_mcp_hooked_v9`). The task's checker (`harbor_tasks/pi-s01/tests/check.py`) picks the v0.9 checker for a v0.9 record and the v0.7 one otherwise; a v0.9
record in a task with no v0.9 checker is rejected, never graded by the older one. A profile of the wrong world version is refused at build time.
Use `--world-version v09` with the build, run-all and entry-point scripts (`run_episode(..., profile='full_v1_v9', world_version='v09')`).
A later scenario (S02) is the same kind of row: its session class, checker, fixtures and profiles; the container, daemon and driver do not change.

## Not done

No live model, no Gemma or NVIDIA route. The adviser model and what-if tools are not in the profiles yet; they arrive as profile changes, and the container picks
them up because it builds from the profile (a module imported only inside a function must be added to `AGENT_LAZY` in the build script). CI runs the structure,
property and fuzz tests but skips the container tests unless `harbor`, Docker and npm are present.

## Final profile in the container: full_v3_v9 (advisor and what-if)

The v0.9 task now defaults to `full_v3_v9` (manager, start plan, skills, four hooks, calculators, advice on request, `calc_whatif`). The advisor call
goes from the world server (root, in the container) over the container's loopback relay to the host model shim, so the container holds no key. The task
builder writes `options.json` with `advisor: true`; the agent step writes the shim address and token into root-only `/opt/scw/advisor.env`; the world daemon
reads it when the first connection arrives and gives it to its child server only. The agent user cannot read it. `--advisor-model` replaces the profile's
advisor model for a rehearsal.

The advisor is `glm5.3`, priced from the separate advisor table (PR 157). The stand-in plan lists it as `{'id': 'glm5.3', 'provider': 'sarvam', 'role': 'advisor'}`
with the table's hash, behind a throwaway Sarvam ledger, so the committed project ledger is never touched. The first rehearsal showed one trap: with a
run allowance of INR 1 the shim refuses the advisor call (402) because its worst-case price passes the allowance; the stand-in uses INR 100 of a throwaway ledger.

Recorded: `evidence/harbor-pi-full-v3-v9/cover/` (five cases, every part fired incl. advisor and what-if, checker reward 1, sealed). Not exercised: the error hook.
This shows the parts work inside the container, not that they help a model.

## Episode time limit and Harbor log (for the benchmark runner)

The in-container driver now enforces `timeout_sec` as a limit on the WHOLE episode (it was only per Pi call). At the limit it writes `pi_result.json` with
`stop: "time_limit: episode over N s"` and exits; a crash writes `stop: "driver_error: ..."`. So a too-slow model leaves a driver stop (the model's own
result, graded by the checker as incomplete) and is not mistaken for a lost run. The host's exec backstop is `limit + 120` s. `run_episode` also writes
`harbor_run.json` under `out` (return code, stderr and stdout tails with the token removed; a hang is recorded as `timed_out_after_sec`) and returns
`harbor_returncode` and `harbor_run`. Tested with a stand-in that sleeps (`SCW_STANDIN=slow`) in a real container.

## Pi's own session is saved before the container goes (issue #168)

The driver copies Pi's session files (text only) to `/logs/agent/pi_session/` and writes `/logs/agent/session_saved.json` (files and bytes saved, what was skipped, any error). It does this on a normal end, a crash, the episode time limit and a stop signal. The run token, key-shaped strings and bearer headers are removed before anything is written. Links, binary files and anything over the size limits (400 files, 30 MB in all, 8 MB each) are skipped and listed. A failed save is recorded and never costs the episode its own record. The world, checker and scenario files are never read. Files from NVIDIA trial-route models stay internal only: do not move them into the repo.
