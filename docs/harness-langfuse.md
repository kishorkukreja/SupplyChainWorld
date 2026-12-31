# Langfuse export for Pi harness runs

Status: built, tested with a fake client only. No trace has been sent to Langfuse yet (Kish asked for it on 2026-12-31). OFF by default.

`src/supplychainworld/harness_langfuse.py` turns one finished episode into one Langfuse trace, in the same shape and under the same rules as the older eval19 traces (PR #50, `docs/tracing.md`). `scripts/harness_langfuse_export.py RUN_ID` sends a whole finished run afterwards.

| Langfuse | What we send |
|---|---|
| Trace | One per episode, named `run-s01-episode-pi-<model>`, tagged with the arm, the status and the short configuration hash. The id comes from the run label and the step, so sending twice does not duplicate. |
| `agent` observation | The step (fixture, arm, repeat), the outcome, the checker's measures, the manager summary, requests and INR. |
| `generation` | One per model call: the model name, the messages shown (system prompt, first observation, last 8 exchanges), the reply or tool call, token counts, latency and finish reason from the run row's request log. |
| `tool` | One per tool result: the arguments, the world's reply, accepted or refused. |
| Scores | One per checker fact (feasible, replay, completed, invalid actions, leaks, each measure, INR). Measures say PROVISIONAL, needs practitioner value. |

## Rules (tested in `tests/test_harness_langfuse.py`)

- Off unless `SCW_LANGFUSE=1` and the three Langfuse variables are set. The module never reads, prints or stores a key.
- Never for the NVIDIA route (its trial terms bar distributing outputs), however the provider or model is named.
- Only what the model was shown or said, from Pi's session log. The hidden scenario file is never read. The plan is scanned for hidden-key names, private markers, the other fixtures' names and any private string, and refused (not redacted) on a hit. The root input names the fixture on purpose, as the older traces do.
- Secret-looking strings are replaced, credential-named keys dropped. A failure never raises and never half-sends.
- Business numbers are PROVISIONAL, needs practitioner value. Nothing here claims model ability.

## Limits

- Pi session logs are copied by `scripts/harness_bare_run.py` to the git-ignored `evidence/harness-bare-check/diagnostics/` on the machine that ran. They are not committed and not kept for the NVIDIA route. A run can be exported only on a machine that still has them; an episode with no log is reported, not guessed. Logs from a restarted run are matched by model, kind, fixture and repeat to the latest unused log that started before the row was written.
- Sent after the run, so Langfuse timestamps are export time; real latency is in each generation's metadata.
- The step's INR is on the root and as a score, not per generation (the run row's per-request log holds tokens and latency only).
