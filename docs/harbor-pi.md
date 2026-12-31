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

## World version v9

The v0.9 world server now exists (`world_mcp_v9`, PR 148), but `full_v1` is not wired to it yet (the manager thread is doing that). A row in
`WORLD_VERSIONS` names the session class that builds the first observation, the checker module and the fixture file
(`fixtures/dynamic/v0.9/scenarios.json`); the world server module comes from the profile, so nothing else in the container changes.

## Not done

No live model, no Gemma or NVIDIA route. No v0.9 row yet. The adviser model and what-if tools are not in `full_v1` yet; they arrive as profile
changes, and the container picks them up because it builds from the profile (a new `harness_*.py` module is copied by import scan, a module
imported only inside a function must be added to `AGENT_LAZY` in the build script). CI runs the structure, property and fuzz tests but skips the container tests unless `harbor`, Docker and npm are present.
