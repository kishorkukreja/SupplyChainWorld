# Harness stage 1: stock Pi skeleton (issue #57)

Design: `docs/harness-v0.8-design.md`, section 5.21. All world numbers are PROVISIONAL, needs practitioner value. No model call was made; the model is a local stand-in server. Nothing here says anything about model ability.

## What exists

| Part | File |
|---|---|
| Pi pinned to 1.12.0 with lockfile (Node 22.19 or newer, install scripts off) | `harness/pi/package.json`, `package-lock.json` |
| Pi bare: switches, flags, settings, config hash, v0.7 reference as data | `src/supplychainworld/harness_config.py` |
| Python runner that drives `pi --mode rpc`, one process per session, run record with config hash | `harness_pi_runner.py` |
| Stand-in model server (OpenAI protocol, scripted) | `harness_standin.py` |
| Frozen prompt and six tool definitions, written from the v0.7 sources | `harness/pi/bare/`, `scripts/generate_harness_bare.py` |
| Test-only MCP server (not the S01 world; that is #101) | `tests/support/mcp_stub.py` |

Pi bare = our v0.7 system prompt, the six world tools over MCP with direct exposure, no extension, skill, prompt template, theme, context file or built-in tool, `--offline`, no compaction, no project trust. Pi adds only a model line and a working-directory line to the prompt (tested).

## Findings about stock Pi 1.12.0 (checked on this build)

1. **Pi's MCP client does not pass its tool call id to the server.** The design assumed the world could key idempotency on Pi's tool call id. Through MCP it cannot. #101 needs another key: the world's own `action_id` on commits (already in the v0.7 schema), or a small first-party Pi extension that adds the id. Decision for #101.
2. **After a kill, a tool call with no stored result comes back as "No result provided".** Pi neither repeats it nor says whether it ran. A careful model asks again, so the world must be safe against a repeat (action_id). The kill test covers this: every commitment applied exactly once under random kills.
3. Tool names the model sees are `mcp__world__<name>`, not the bare v0.7 names. The prefix is in the config hash.
4. The v0.7 tool schemas reject unknown fields, so only `commit_recovery` carries `action_id`.
5. Nothing reached a canary proxy during a bare session (no other network call from Pi). Checked for the bare session only.

## Not done here (other issues)

World as MCP server with idempotency (#101), model shim with free-only guard and INR cap (#102), Pi MCP config for the world with plan-only servers (#103). Every non-default switch raises `NotBuiltYet`.

## Traceability (#57, revised acceptance)

| Criterion | Tests |
|---|---|
| Pi pinned with version and lockfile | `test_harness_config.Pinning.test_pi_is_pinned_exactly_in_package_and_lockfile` |
| Pi bare defined; config hash recorded in every run | `test_harness_config.ConfigHash` (property), `test_harness_pi_runtime.BareEndToEnd.test_a_whole_bare_session` (record), `test_the_config_hash_does_not_depend_on_the_machine` |
| Switch list as data, all off by default, others refused | `test_harness_config.SwitchProperties` (property, fuzz), `BareEndToEnd.test_a_non_default_switch_cannot_start_a_session` |
| Today's v0.7 loop described and pinned | `test_harness_config.V07Reference`, `Pinning.test_the_bare_inputs_equal_the_v07_sources` |
| Kill-and-resume leaves each action applied once | `test_harness_pi_runtime.KillAndResume` (property, Hypothesis, real SIGKILL) |
| Checker unchanged, imports no harness or simulator code | `test_harness_config.Independence`; existing AST tests untouched |
| `harness_*` naming | `Independence.test_the_harness_modules_import_no_v07_loop_or_world_code` |
| Malformed model replies | `test_harness_pi_runtime.FuzzModelReplies` |
| No credential reaches the child, no outside network call | `BareEndToEnd.test_a_whole_bare_session` |

Gaps: the old criterion "with all switches off the prompts and recorded run equal v0.7" is replaced by the revised plan (Pi bare is the baseline; a bridge arm compares to v0.7 later). The kill test uses the stub, not the real world, until #101. Browser tests: no page changed.

# Issue #101: the world over MCP (`world_mcp_v7.py`)

`python -m supplychainworld.world_mcp_v7 --fixture <id> --dir <private dir>` serves the six v0.7 tools over stdio. It wraps `ObservableRunnerV7` unchanged and writes the run record (`episode.json`: transcript, history, scorecard) after every call; the checker and replay read only that. A journal of applied calls is written before each reply, and a restarted server replays it. The first prompt carries the first full observation (`WorldSession.initial_observation()`); later replies carry the changes-only observation, as in v0.7.

Repeat safety is the world's `action_id` on `commit_recovery` (first answer returned, nothing applied). Gap, pinned by a test: calls without a key (`advance_day`, `release_production`, id-less commits) are not repeat safe. A repeat reply re-sends the first reply, including its old observation step, by design.

| Criterion (#101) | Tests |
|---|---|
| Python side writes the record; checker and replay read only it | `test_world_mcp_v7.CheckerAndReplay`, `test_world_mcp_v7_pi.RealWorldThroughPi.check_record` |
| Duplicates and kills leave the state equal to the unduplicated run | `test_world_mcp_v7.RepeatSafety` (property, with crash rebuilds), `test_world_mcp_v7_pi...under_kills` (real Pi, SIGKILL, real world) |
| Rebuild after a crash by replay | `RepeatSafety` (journal rebuild equals clean run) |
| Fuzz: malformed, oversized, odd arguments rejected, state unchanged | `test_world_mcp_v7.Fuzz` |
| No-leak on every result the model sees | `test_world_mcp_v7.NoLeak` (hidden keys, v0.7 leak scan over rebuilt views) |

Gaps: keyless calls (above); the stand-in model is scripted, so nothing here says how a real model behaves after "No result provided".

# Issue #108: an optional `action_id` on all three action tools (`world_mcp_v8.py`, `agent_runner_v8.py`)

Kish chose "Add an optional id in a new version" for the #101 gap. v0.7 files are untouched; the new files sit beside them.

What changed, and what did not:
- The world kernel, state schema, fixtures and the independent checker (`dynamic_verifier_v7`) are the v0.7 ones. Only the tool contract and the runner's tool text changed.
- `commit_recovery`, `release_production` and `advance_day` take an optional string `action_id`. The v0.8 tool and prompt files are generated by `scripts/generate_harness_bare_v8.py` (a test checks the files match the generator). The prompt restates one rule (`once_only`) and adds one (`repeat_id`).
- Repeat rule: the same tool, the same arguments and the same id returns the FIRST answer and applies nothing (one id space across the three tools, kept through crashes by the journal). The same id on a different call is refused (`action_id already used for a different call`), applies nothing and is not recorded. A call without an id behaves exactly as in v0.7 and is a new call each time.
- `tool_set='v0.8'` is now a runnable switch value (arm `pi_custom`, different config hash). `tool_set='v0.7'` (default) is unchanged. `python -m supplychainworld.world_mcp_v8 --tool-set v0.7|v0.8` serves either text from the same server, so the like-for-like arm is v0.7 text on the v8 server.

Does the checker or replay need a new version? The checker does not: tests run it on v8 transcripts (schema label `dyn08-transcript-8`, extra tool field) and it accepts every run and still rejects a tampered one. Replay needs `replay_v8` (a copy of `replay_v7` using the v8 runner), because each recorded view lists the tool definitions, which differ.

Effect on comparison with the eval19-5 results: without ids, the world and the checker's verdict are identical to v0.7 (property test over generated call sequences compares whole episodes). The text the model sees is not identical (one rule restated, one added, an id offered on three tools), so a run with the v0.8 text is a new arm, not a replication of eval19-5. Use v0.7 text on the v8 server for a like-for-like comparison.

Traceability: `tests/test_world_mcp_v8.py` (no id means v0.7, repeats and crashes across all three tools, conflicting ids, checker and replay, tampering, odd ids fuzz, no-leak, tool files vs generator, config hash) and `tests/test_world_mcp_v8_pi.py` (real Pi, SIGKILL at random points, every keyed call on all three tools applied once, final state equal to the uninterrupted run).
Gaps: the stand-in model is scripted, so nothing here shows whether a real model sends ids well. The checker flags an episode with zero attempts, as in v0.7 (pinned).

