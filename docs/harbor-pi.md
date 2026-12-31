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

## World version v9

The new S01 world and checker (`dynamic_v9`, `dynamic_verifier_v9`, `agent_runner_v9`, branch `claude/project-thread-1wqnri`) is not a row yet.
A row needs a world MCP server for v9 (like `world_mcp_checked` for v0.7, which wraps the v0.7 runner and fixtures); that module does not
exist on that branch, and it belongs with the world, not with the container. Once it exists, adding `v09` to `WORLD_VERSIONS` is one entry
(world entry module, checker module, fixture file `fixtures/dynamic/v0.9/scenarios.json`).

## Not done

Pi bare only: the manager, planning, skills and the other harness parts are not in the container yet (waiting on which version to build on). No live model, no Gemma or NVIDIA route. No second world version. CI runs the structure, property and fuzz tests but skips the container test unless `harbor`, Docker and npm are present.
