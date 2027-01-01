# Langfuse export for Pi harness runs

Status: ON by default since 2027-01-01 (Kish: all traces go to Langfuse by default). `SCW_LANGFUSE=0` switches it off (`src/supplychainworld/tracing_v3.py`; the older `tracing.tracing_client` is untouched because committed plans bind it, and still needs `SCW_LANGFUSE=1`). It needs `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`; without them nothing is sent and the run says so.

`src/supplychainworld/harness_langfuse.py` turns one finished episode into one Langfuse trace, in the same shape and under the same rules as the older eval19 traces (PR #50, `docs/tracing.md`). `scripts/harness_langfuse_export.py RUN_ID` sends a whole finished run afterwards.

| Langfuse | What we send |
|---|---|
| Trace | One per episode, named `run-s01-episode-pi-<model>`, tagged with the arm, the status and the short configuration hash. The id comes from the run label and the step, so sending twice does not duplicate. |
| `agent` observation | The step (fixture, arm, repeat), the outcome, the checker's measures, the manager summary, requests and INR. |
| `generation` | One per model call: the model name, the messages shown (system prompt, first observation, last 8 exchanges), the reply or tool call, token counts, latency and finish reason from the run row's request log. |
| `tool` | One per tool result: the arguments, the world's reply, accepted or refused. |
| Scores | One per checker fact (feasible, replay, completed, invalid actions, leaks, each measure, INR). Measures say PROVISIONAL, needs practitioner value. |

## Rules (tested in `tests/test_harness_langfuse.py`)

- On unless `SCW_LANGFUSE=0` (or off, false, no). Missing keys mean nothing is sent, and that is reported. The module never reads, prints or stores a key.
- Start live runs through `PYTHONPATH=src python scripts/run_traced.py scripts/harness_benchmark_run.py <the script's own arguments>` (or `harness_pilot_run.py`). The wrapper runs the script unchanged, then `langfuse_run_export.report_after_run` sends each row and prints one line starting `LANGFUSE:`. The run scripts themselves are bound by the committed plans by file hash, so they are not edited; a later plan should call `report_after_run` inside its own script. `NOTHING SENT` or `NOT SENT` in that line means the run is not fully traced; the reasons are counted (switch off, missing keys, NVIDIA withheld, no session log, refused by the leak scan, failed). It runs after the driver is done, never raises and never changes a verdict, a score, a ledger or an exit code. The report is kept next to the git-ignored session logs as `langfuse_export_<run>.json`. A run started without the wrapper is sent afterwards with `scripts/harness_langfuse_export.py RUN_ID`.
- Harbor runs are covered the same way: the session log of each episode is copied from `/logs/agent/pi_session` into the diagnostics folder by `keep_session_log`.
- The NVIDIA route is withheld (its trial terms bar making outputs available to others), except **Nemotron 3 Ultra**: Kish decided on 2027-01-01 that its runs may go to his own private Langfuse project, knowing the terms are unclear on this (4.2 "make available to others" is undefined; NVIDIA may use inputs and outputs to improve its products, 3.3(iv)). Qwen4 and any other NVIDIA model stay withheld and are counted in the report. The allowance is `ALLOWED_NVIDIA_PREFIXES` in `langfuse_run_export.py`; `harness_langfuse.py` itself is bound by committed plans, so a later plan should move it there. Harbor runs: `scripts/harness_langfuse_export.py RUN_ID --harbor-episodes DIR` stages each `epNNNN/**/pi_session` log.
- Only what the model was shown or said, from Pi's session log. The hidden scenario file is never read. The plan is scanned for hidden-key names, private markers, the other fixtures' names and any private string, and refused (not redacted) on a hit. The root input names the fixture on purpose, as the older traces do.
- Secret-looking strings are replaced, credential-named keys dropped. A failure never raises and never half-sends.
- Business numbers are PROVISIONAL, needs practitioner value. Nothing here claims model ability.

## Limits

- Pi session logs are copied by `scripts/harness_bare_run.py` to the git-ignored `evidence/harness-bare-check/diagnostics/` on the machine that ran. They are not committed and not kept for the NVIDIA route. A run can be exported only on a machine that still has them; an episode with no log is reported, not guessed. Logs from a restarted run are matched by model, kind, fixture and repeat to the latest unused log that started before the row was written.
- Sent after the run, so Langfuse timestamps are export time; real latency is in each generation's metadata.
- The step's INR is on the root and as a score, not per generation (the run row's per-request log holds tokens and latency only).

## Install

`langfuse` is pinned in the base dependencies of `pyproject.toml` (`pip install -e .` is enough). `scripts/run_traced.py` prints a `LANGFUSE WARNING` before the run if the switch is off, keys are missing or the package is absent, and the run's last line then says NOTHING SENT with the reason.
