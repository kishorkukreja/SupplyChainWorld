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

# Issue #102: the model shim (`harness_model_shim.py`)

A local OpenAI-compatible service. Pi's only provider points at it (dummy key); the shim holds the real keys, in the Python process only. It has no network code: the caller passes the base transports (tests pass mocks). A live run needs Kish's go and a committed plan, and builds its transports outside this module.

The money rules are the existing guards, reused: OpenRouter models only through `llm_adapter.AdapterConfig` (`:free` ids, USD 0), Sarvam models only through `sarvam_adapter.SarvamConfig` and `SarvamTransport` (reserve the worst case before sending, INR 10000 cap, restart-safe ledger), both behind `eval19.Guard` (request cap, breaker, private-marker scan) and `llm_adapter.chat_request` (bounded retries). A plan is built only through those guards, so a model that fails them cannot be in it. Anything unclear is refused and nothing is sent: unknown or missing model, malformed request, no transport, a stopped provider. Forwarded fields are a whitelist (Pi's `store`, `stream_options`, its key and the rest are dropped).

Length-aware handling uses the v0.7 `LengthPolicy`: a cut reply is retried at a doubled output cap (never above the ceiling) with the cut nudge, each retry a counted and reserved call; when the budget ends the reply goes back with `finish_reason: length`. USD and INR are separate counters. A non-zero OpenRouter cost report stops that provider. A provider reporting more than the request allowed stops all later Sarvam calls (existing rule).

Per-model JSON-in-text translation exists as an opt-in per plan entry (`translation: json_in_text`), exact-shape only, fuzzed. **It is not validated against any real model.** That check needs live calls and Kish's go, so it is not claimed here.

| Criterion (#102) | Tests |
|---|---|
| Model not in the plan, or a call that would pass the cap, refused and nothing sent | `test_harness_model_shim.PlanGuards`, `Refusals`, `Caps.test_a_call_that_could_pass_the_cap_is_refused_and_not_sent` |
| Every call, retry and repair counted; USD and INR never mixed | `Caps` (property on the INR cap, request cap counts retries, separate counters, non-zero USD stops) |
| Length-aware behaviour kept | `LengthAware` |
| Native tool calls through the shim, per model; translation tested before trusted | `test_harness_model_shim_pi` (real Pi, native calls, both providers); `Translation` (unit, fuzz). Per-real-model check: gap |
| Node makes no other call with outbound blocked | canary-proxy check, now also through the shim: `test_harness_model_shim_pi.NoOtherNetworkCallThroughTheShim`. Limit: the canary sees only traffic that honours the proxy variables; a true network-namespace block was not run |
| Caps never exceeded under any cost sequence; fuzz; no credentials in logs | `Caps`, `Refusals`, `NoLeakOfCredentials` (found and fixed one leak: a provider error echoing the other provider's key) |
| Mocked transport only | all of the above |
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

Independent read-only review of #102 (a fresh reviewer, given the diff and the rules): no way found past the INR 10000 cap, to a paid OpenRouter model, or to a model outside the plan. It found and demonstrated seven problems, all fixed and pinned in `test_harness_model_shim.ReviewFindings`: a Sarvam model with no transport drained the budget (reserved, retried, 47 INR for one request, no call made); no ledger meant a restart gave the cap back; the request cap reset on restart; two shims on one ledger could double the cap; a raising transport could print a key through the server's traceback; an empty key still sent; deeply nested JSON crashed a handler. Also fixed: OpenRouter 402 now stops that provider, success replies are redacted, a stalled client times out. Two items were first left as noted and then fixed on Kish's instruction (see the next paragraph).

Limits fixed after review (Kish, "Fix limits 1 and 2 first"):
1. Billing. The frozen `SarvamTransport` treats every 4xx as not billed. It stays as it is. `BillingSafeTransport` now sits under it and passes on a 4xx as "not billed" only for 400, 401, 403, 404, 405, 413, 415, 422 and 429 (and 402, which the frozen code handles as credits exhausted). Any other 4xx, such as 408 or 499, is passed up as a 504, which the frozen code already counts at the worst case, against the INR cap and across restarts. Tests: `SarvamBilling`.
2. Caller check. `ShimServer` makes a random token per server (`secrets.token_urlsafe`), compared in constant time against the bearer key. Our runner gives that token to Pi as its API key (`PiRpcSession(api_key=server.token)`). The server also refuses any Host other than its own `127.0.0.1:port` or `localhost:port`, and any request that carries an Origin header (Pi sends none, a browser always does). The token is not logged, is not in error bodies, and is not in the run record or the config hash; it sits only in the private agent directory's `models.json` for the life of the run. Tests: `CallerCheck` and the Pi tests.

Review of those two fixes (fresh read-only reviewer): it found one more hole, which is fixed: a non-int status such as 408.0 slipped past the wrapper and the frozen code counted it as free. The wrapper now passes a status through unchanged only when it is a real int and is 200, 402 or on the clear-refusal list; anything else, including odd return shapes, is a 504 and costs the worst case. Also fixed: a duplicate Host or Authorization header is refused (400), and the agent directory is 0700 with `models.json` 0600. Left as is, noted: the one-shim lock and the cap ledger are per `ledger_dir`, so two shims given different directories each get a full cap; the runner must always use the one ledger directory of the run.

Sarvam total (owner decision 2026-12-29: INR 10000 in total across all runs, including past spend): the shim now opens only the committed project ledger `config/sarvam_total_ledger.jsonl` (`harness_sarvam_total.py`). Starting balance INR 160.43 (eval19-5 recorded 70.43, eval19-3 estimated 90 from the notes' 86, rounded up, PROVISIONAL). Missing, damaged, baseline-altered or other ledgers refuse the plan; `check_remote` refuses when origin/main holds spend this copy lacks. Tests: `tests/test_harness_sarvam_total.py` (committed baseline pinned and checked against the eval19-5 evidence ledger, refusals, two runs in a row, a fresh environment, a run crossing the remaining total, property over runs and restarts, git remote check, who may touch the spend classes). Not preventable in software: two sessions starting before either pushes. Frozen old run scripts keep their own per-run ledgers and cannot be blocked without editing them; they are reported, and a pin stops new code doing the same. See docs/sarvam.md.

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


# Issue #103: Pi's built-in MCP connected to the world, and only to servers the plan names (`harness_mcp.py`)

No bridge was written: stock Pi has MCP built in. This stage is configuration and rules.

What is built:
- `mcp.json` in the private agent directory holds the `world` server (ours) and, only when the switch `extra_mcp_servers` is `on`, the servers the plan names (at most 4). The switch is off by default. `harness_mcp.validate_extra_servers` refuses: the name `world`, names that share a tool namespace (`a-b` and `a_b`), any network field (`url`, `type`, `headers`, `auth`, `transport`: refused as not built), unknown fields, credential-looking env names, and a server that does not pin its tools (name, description, input schema).
- Pinned tools are part of the configuration hash; so are the world tools' names and descriptions (already were). The hash does not depend on where a server runs.
- Decoy files never start a server: a project `.pi/mcp.json`, a `.mcp.json` in the working directory and a home `~/.pi/agent/mcp.json` were tested against real Pi, with a network decoy pointed at a listener that counts connections. None started, none was contacted. This holds because the run sets `defaultProjectTrust: never`, `--no-approve` and a private agent directory.
- No-leak: the real S01 world through real Pi, with the model's every request scanned for the hidden keys.

FINDINGS about Pi 1.12.0, from tests against the real binary:
- A tool list that changes mid-run is NOT blocked by Pi: after a list-changed notice Pi re-reads the list and offers the new tool on its next turn. Closed by failing closed in our own part: the shim in front of the model (`ShimServer(expected_tools=...)`, given `PiRpcSession.expected_request_tools()`) compares the tools of EVERY model request with the pins (name, description, schema). On any difference it refuses the request (409, nothing is forwarded), records the reason, and refuses every later request too; the run record then has `valid: false` and `invalid_reasons`. Window that remains: none for the model, because the check runs on each request before it is forwarded, so no model ever receives an unpinned tool. What is not covered: a server that changes what a pinned tool DOES while keeping its name, description and schema; and a run that does not put the shim in front (the record then says `tool_list_guard: false`).
- A malformed tool list fails closed: the model gets no tools, and a call to one is an error, not an action. A malformed call reply does not crash or hang the run.
- A 3 MB tool output is cut by Pi before the model sees it (a short notice instead).

Traceability: `tests/test_harness_mcp.py` (plan rules incl. Hypothesis fuzz, hash changes per pinned field, switch off by default, named extra server, decoys, no-leak, malformed, huge, list change through the real shim in front of real Pi, guard unit test). `tests/support/mcp_misbehave.py` is the misbehaving test server.
Gaps: a pinned tool whose behaviour changes behind an unchanged description is not detected; the guard needs the shim in front (the record says whether it was); the stand-in model is scripted; no real model call was made.

# Issue #58: the context package builder and the state record (`harness_context.py`, stage 2)

One place builds every prompt the harness sends. Switches `state_record` (off, on) and `context_package` (`v0.7_prompt`, `v0.8_package`) are now runnable; the default is the v0.7 text.

- `StateRecord` rebuilds the agent's complete view from the observations it was shown (first full, then changes only), with this module's own code. It does not import the world, runner or checker (an AST test enforces it), so comparing it with the world's view means something. An update is atomic: an out-of-order, malformed, mistyped or too deeply nested observation is refused and the record is unchanged. A verbatim repeat of an old observation (a repeated `action_id` returns the first answer) is accepted as a repeat; the same step with different content is refused.
- `ContextBuilder` builds the first prompt and the resume prompt ("complete view as of step N"). With `v0.7_prompt` the text equals what v0.7's own tracker produces, byte for byte (property test against v0.7's `ViewTracker`). With `v0.8_package` it is one labelled package (`harness-context-1`) holding a single `state` section; plan, skills and notes sections do not exist yet and each later stage must add its own with a no-leak test. `v0.8_package` needs `state_record=on`.
- Every package is scanned before it is returned (hidden key names, the guard's private markers, the fixture's name, any known private string); a package that fails is refused (`ContextLeak`) and never returned.
- `PackageLog` records every package and, through `ShimServer(request_hook=...)`, every model request Pi makes (the real per-call context). A request that fails the scan is not forwarded: 409, the run record says `valid: false` with the reason, every later request is refused too, and the log keeps that request by hash only.

Traceability: `tests/test_harness_context.py` (record equals the world's view after every step of generated action sequences incl. repeated ids and invalid calls; the record's apply code against the world's diff code on arbitrary values; every package holds only the six view fields and no private text; hidden text in the view is refused; default text equals v0.7; fuzz of malformed, repeated, out-of-order, deep and huge observations; log; independence) and `tests/test_harness_context_pi.py` (a whole episode through real Pi, the real world, the shim hook, the independent checker and replay; the default first message reaches the model untouched; a leaking request never reaches the model).
Gaps: the scan is a text search (case-folded, decoded), so it finds the listed hidden names and the fixture name, not an arbitrary value copied out of hidden data (a no-leak test per later view must add the values it knows). The record only knows what the world's observations carry; if the world omitted a visible fact the record would too. The stand-in model is scripted; no real model call was made.

Independent read-only review of #58 (a fresh reviewer, given the diff and the rules, not my conclusions): rules 2 (record equals view) and 3 (default text equals v0.7) held in everything it tried. It demonstrated two problems and one unproven risk, all fixed and pinned in `test_harness_context.ReviewFindings`: (1) the scan was a plain case-sensitive substring search on raw text, so a name written with JSON escapes (a backslash-u code), in other case, or in a UTF-16 body passed while the model would see it; the scan now looks at the raw text and at every decoded key and string (and strings that hold JSON), ignores case, and refuses a body that is not valid UTF-8 JSON; (2) a caller's private string was copied into the problem message, the log and the exception; a problem now names it by position only; (3, unproven) the shim's check was not serialised, so a clean request could in principle race a leaking one; the check now runs under a lock and a concurrent test covers it. Still not detectable by a substring scan, by design: a value copied out of hidden data under another name (for example a hidden day shown as a plain number). A no-leak test per later view must check the values it knows.


# Issue #59: domain state schema, level 0 calculators, moving average and the check before each action (stage 3)

Three new modules and one world server, all beside the old ones: `harness_domain.py` (schema, calculators, tool definitions), `harness_precheck.py` (the check and its blocked-attempts file), `world_mcp_checked.py` (the world server with both parts, `world_mcp_v8` untouched). New switches are runnable and off by default: `hooks_before=on`, `repair_retries` 0, 1 or 2 (needs `hooks_before=on`; with the check on and no value the limit is 1), `domain_tools=calculators`. `calculators_plus_advisors` is not built. With everything off the server's replies equal `world_mcp_v8`'s byte for byte (property test). Decided by the coordinator, not by Kish, and easy to change: the check runs in our Python code, not in a Node hook, so this PR adds no Node code.

- **Domain state:** `domain_state(view)` rebuilds one agreed shape (inventory, inbound lots, orders with their contract terms, today's offers, the recovery budget, commitments) from the visible view with a fixed whitelist; a malformed view raises `DomainError` and nothing else. It does not import the world, runner or checker (AST test).
- **Calculators** (read-only, no step, not a world action, not in the daily call limit): recovery cost and arrival from today's offer; lateness cost of an order over its next N closes (today's is the first; closes already charged are not counted again) with its penalty terms, penalty so far, cap and cancel day; days of cover, safety stock, reorder point, EOQ; moving average (no dependency). The state shows no service level, demand spread, ordering cost or holding cost, so for those the CALLER passes the numbers in; nothing is invented, and they are PROVISIONAL, needs practitioner value. The four tools are pinned in the configuration hash like every other tool.
- **The check before each action** mirrors the rules the view states (positive whole quantity, offer open today, units available, recovery budget, once-a-day release, capacity, material on hand, open demand, no recovery before a signal, a repeated purchase without a distinct id). A blocked call is not sent to the world, changes nothing, is not an attempt and is not in the transcript the checker reads. It is written to `blocked_attempts.jsonl`, so blocked attempts are counted apart from the checker's invalid actions (`BlockedLog.summary()`). A repeat of an `action_id` the world already knows goes to the world untouched, so the idempotent answer is never replaced by a block. Calls the check does not understand are not blocked: the world refuses them as before, so a bug in the check cannot hide a call from the world.
- **Retry limit** (my design choice for this stage, PROVISIONAL): a blocked call sent again unchanged on the same day is blocked again until it has been blocked `limit + 1` times; the next identical call is passed to the world, which refuses it, and that counts as an invalid action for the checker as usual. So the check cannot trap an agent and a persistent error still shows up in the checker. The file is the only state, so a restart gives the same answer.
- **It is a kind of help:** it can raise the visible score by hiding errors. It is always a labelled arm (`hooks_before`), off by default, and the blocked count is reported with it.
- `harness_config.checked_server_args` / `check_checked_server_args`, wired into `PiRpcSession`, refuse a world server whose settings differ from the switches, so a hash cannot describe a run that did not happen.

FINDINGS: the generated differential tests show the check is sound (it never blocked a call the world accepted, over 40-step sequences on all five fixtures) and complete for the rules it names (every world refusal for those rules was blocked first). Two rules, open demand and a repeated purchase, are rarely reached by generated sequences, so they are pinned by hand-built scripts against the real world. Mutation checks (one rule removed or loosened at a time) are caught by the tests.

Traceability: `tests/test_harness_domain.py` (calculators against independent references and against the world's own penalty and cost records; the schema equals the view after every step; only whitelisted fields; two worlds that differ only in a hidden delay give identical calculator and check outputs while their views are equal; the check against the real world in both directions; blocked calls leave no trace in the record; retry limits 0, 1, 2; restart; known `action_id` repeats; switches off equal v0.8; the checker and replay accept runs with the check on; calculator calls leave the world record unchanged; fuzz of every tool and of damaged views; switches and server arguments; a whole episode through stock Pi; a blocked action through Pi; a mismatched server refused).
Gaps: the check mirrors rules stated in text, so a rule change in a later world version needs the check updated (the differential tests will fail if it is not). A kill between writing a block and replying makes the model's next retry count one more. Calculator outputs are arithmetic: whether a model uses them well is not measured, and a model that copies them is not an independent result. `world_mcp_checked` offers tool sets v0.7, v0.8 and v0.8_described (the text arm of #113), but not trimmed output (#75): that combination is refused by name (`output_shaping=trimmed` with the check or calculators) until someone builds it. `checked_server_args` sits beside the server-argument check of #75, and both run in `PiRpcSession`. The stand-in model is scripted; no real model call was made.

Independent read-only review of #59 (a fresh reviewer, given the diff and the rules, not my conclusions). It demonstrated eight problems, all fixed and pinned in `tests/test_harness_domain.ReviewFindings`: (1) a `calc_inventory` call with an unhashable `kind` crashed the whole world server; (2) huge integers (and a denormal divisor) raised OverflowError the same way; now every comparison is made on the integer itself and any arithmetic error becomes a refusal; (3) a calculator could return `Infinity` or `-0.0`, which is not valid JSON or a clean number; every result is now checked finite; (4) the check wrongly blocked a null `action_id` and an `auto-` id on `release_production` and `advance_day`, which the world accepts; it now blocks only what the world refuses (an empty or non-text id, and `auto-` on `commit_recovery`), pinned against the real world for every id kind; (5) `lateness_cost` counted closes already in the penalty twice for an order already late; it now counts from today's close and is tested against the world's own ledger on every day, including after the due day; (6) the server-argument check missed `--hooks-before=on` and abbreviations; it now reads the arguments with the same argparse rules as the server and refuses any unknown flag; (7) a huge blocked quantity was echoed in the reason and written in full to the file; numbers in reasons are bounded and stored arguments are cut at 500 characters, and the retry count is kept in memory from the file instead of re-reading it on every call; (8) `repair_retries` off and 1 gave two hashes for one behaviour; with the check on, the default limit 1 is now written into the switches. Also from the review: a bug in the check now fails open (the call goes to the world).
The re-check of those fixes by the same reviewer held for all eight and found three smaller problems, fixed or documented: a line torn by a kill in the blocked file stopped the server from starting (the torn line is now skipped, since that block was never answered); the check failing open left no trace (a fault is now counted in `check_faults.jsonl` and in `BlockedLog.summary()`, so an arm whose check is broken does not look like one that works); and the retry count is held in memory from the file, so two live servers on one directory would each count alone (one server per directory is the rule, written in the code).

# Issue #113: tool text review arm `tool_set=v0.8_described` (stage 2, split out of #75)

A new value of the `tool_set` switch, off by default. The v0.7 and v0.8 text and files are untouched (their hashes are pinned in a test). The new tool file `harness/pi/bare/world_tools_v8d.json` and the reader's document `docs/harness-tool-text-v8d.md` (every tool, before and after, plain language) are written by `scripts/generate_harness_bare_v8d.py`; a test fails if the files differ from what the script writes. The system prompt is the v0.8 prompt.

The rule, so a reader can check it: a sentence of a tool description is removed only when it is word for word in the v0.8 system prompt (which the model sees on every request) and is not the first sentence of that description. Each tool then gets one unit line and one example call, and `action_id` gets `minLength 1` and `maxLength 64`. Tool names, argument names, required lists, enums and minimums are unchanged, so the world and the checker are unchanged; the replies to the same calls are byte for byte the same on both texts (property test).

FINDINGS, from tests against real Pi: with the v0.8 text the world refused an empty `action_id` but accepted a 65-character one; with the new text Pi refuses both ("Validation failed ... expected at most 64 characters") before the world sees the call, and the model gets that message back. Total tool description text falls from about 8.6 KB to about 1.5 KB; the removed text is still in the prompt.

Traceability: `tests/test_harness_tool_text.py` (old files frozen; default stays `pi_bare`; the new arm changes the config hash and keeps the v0.8 prompt; generator output pinned; schemas only tightened; every removed sentence is in the prompt and every other one stays, including a property test with generated extra sentences; every example call is valid against its own schema; unit lines present; no hidden state in the text; same calls give identical replies on both texts (Hypothesis); unknown and near-miss tool_set values refused; stock Pi offers exactly the new text and a whole episode passes the checker and replay; Pi refuses a bad `action_id`).
Gaps: wording moves scores, so whether the new text is better is not tested here and is not claimed; it is a separate arm to compare. The unit lines and examples are PROVISIONAL, needs practitioner value. The stand-in model is scripted; no real model call was made.

# Issue #75: trimmed read output, and the server and switches must agree (`world_mcp_shaped.py`)

Switch `output_shaping` (v0.7, trimmed) is now runnable. It sits in a new server module beside `world_mcp_v8` (untouched).
- What `trimmed` changes: only the TEXT of a whole-view `read_state` reply (no section, or section `all`). The static `rules.conventions` block, about half of that reply (5.3 of 10.8 KB on S01) and already given in full in the first observation, is replaced by a short note. `read_state` with section `rules` still returns it in full, so no fact is out of reach (property test: the trimmed whole view plus the rules section equals the plain whole view). Action replies, observations and the transcript the checker reads are byte-identical to v0.8 (property tests), so the state record of #58 still equals the world's view.
- Not changed: the tool names and descriptions. The v0.8 text of #108 (an optional `action_id`) is the only tool-text change so far. The review the issue asks for (state the unit, an example of a good call, stricter schemas) is NOT done here: wording moves scores a lot, so it should be its own arm (`tool_set` value) with a tool-text diff for Kish to read. Reported as open, not as passing.
- A fault found on the way: the configuration hash said `tool_set=v0.7` while the world server served the v0.8 tool text (the server's own default), so a hash could describe a run that did not happen. `harness_config.world_server_args` now builds the server arguments from the switches, and `PiRpcSession` refuses a server whose `--tool-set` or `--output-shaping` differs from the switches. Two #58 tests relied on the mismatch and now use `world_server_args`.
- Comparison: a trimmed run is a new arm, not a replication of eval19-5. The like-for-like arm is `output_shaping=v0.7`.

Traceability: `tests/test_world_shaped.py` (only a whole-view read differs and only by the conventions; transcript equal; no fact out of reach; state record still equals the view; no private text; size; fuzz of `shape_reply` on any tool, arguments and text, idempotent; every switch pair against the server check; the runner refuses a disagreeing server; a whole episode through real Pi, the independent checker and replay).
Gaps: the saving is one block of one read; the model-visible tool descriptions (which repeat the conventions) are unchanged, so most of the per-request weight is untouched until the tool-text arm exists. A real model's use of `read_state` is not measured. No real model call was made.

## Issue #76: hooks, permissions and trace fields (stage 3, second PR)

**What it adds, all off by default.** Switches `hooks_after`, `hooks_day_end`, `hooks_error` (each off or on) and a new switch `permissions` (`all`, `read_commit`, `read_only`). New files: `harness_hooks.py` (pure rules), `world_mcp_hooked.py` (the world server with them), `harness_trace.py` (the harness block for a run record or trace plan). `harness_config.py` and `harness_pi_runner.py` change slightly: the permission mode feeds the hash, the pinned tool list and Pi's flags, and the runner starts Pi with the flags the configuration holds.

**Reuse and Node.** Pi's own extension hooks are TypeScript files that run inside the Pi process. They cannot see the world's journal or idempotency keys, so the three hooks are Python in the world server. Permissions use stock Pi's own `--exclude-tools` (the tool is never declared to the model) plus a typed refusal in the world server as a second layer. **This PR adds no Node code and no third-party package.**

**Hooks (fixed code, no model).** After an action: one line per call that reached the world in `hook_events.jsonl` (tool, action id, hash of the arguments, accepted, reason, day, hash of the visible view). End of day: one summary line when a day closes (counts, budget from the shared state shape). Drift from a plan is written as "not measurable: no plan is set", because no plan exists before stage 4. On an error: a read that raises is tried once more; an action that raises is never repeated and stops the server for further calls, so a half-applied action is not followed by more. Only the exception type is written, never its text. A restart replays the journal, so the file is rebuilt to the same lines.

**Permissions.** `read` = the three read tools and the calculators, `commit` = `commit_recovery` and `release_production`, `advance` = `advance_day`. A tool that is not granted is not listed, Pi does not declare it, and a call that reaches the server anyway gets a typed refusal (`refused_by: permissions`) and changes nothing. An unknown tool name has no authority and is never granted.

**Trace fields.** `harness_block` holds the switch settings, the configuration hash, hook decision counts, blocked attempts, permission refusals and the hashes of the context packages and model requests already logged by `PackageLog`. `add_to_plan` puts it on a trace plan from `tracing` (version 1, untouched). The Langfuse export of version 1 sends only a fixed list of metadata keys, so only the tags (switch settings and a short hash) leave the machine, and only with `SCW_LANGFUSE=1`.

**Tests (tests/test_harness_hooks.py).** Property: replies are identical with the hooks on or off; the hook file is a function of the journal (restart, torn, planted, empty or missing file); one after line per journaled call and one summary per closed day; an ungranted tool never changes the world, in any mode. Fuzz: unknown tool names, hostile arguments and garbage JSON-RPC lines. Error hook against a failing world. No-leak scan of every hook line and bounded line length. Configuration (hash, tools and flag change together; arguments must match the switches). Through stock Pi: the excluded tool is not declared, a call to it changes nothing, a whole episode with all hooks on is accepted by the independent checker and replay, and the request bodies sent to the model are the same with the hooks on or off. Seven mutations were tried (all granted, unknown tool granted, no rebuild at start, action retried, exception text written, flag dropped, day end on a refused advance); six are caught and the seventh is an equivalent mutant (a refused advance cannot change the day).

**Gaps, stated plainly.**
- `drift` is not measured until a plan exists (stage 4).
- The error hook stops the server after a failed action; recovery is a restart from the journal. It does not repair state.
- A tool whose behaviour changes while its description stays the same is still not detected (as in #110).
- The after-action hook does not "update the state record": the state record is built by the context builder from the world's views (#58), and a hook that changed it would change what the model sees. The hook logs only.
- Container isolation is left out (sandbox work); permissions here are for tools, not for the machine.
- Trimmed output (#75) is not combined with this server; that is refused by name.
- No real model call was made. Business numbers stay PROVISIONAL, needs practitioner value.
