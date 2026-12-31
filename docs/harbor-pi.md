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

## Not done

Pi bare only: the manager, planning, skills and the other harness parts are not in the container yet (waiting on which version to build on). No live model, no Gemma or NVIDIA route. No second world version. CI runs the structure, property and fuzz tests but skips the container test unless `harbor`, Docker and npm are present. Running all five fixtures in one go is a loop over the generated tasks, not yet scripted as one command.
