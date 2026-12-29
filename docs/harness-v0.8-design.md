# v0.8 agent harness: design

Status: DESIGN ONLY. No code, no model call, no spending. Written 2026-11-30 for Kish to read and decide. Everything here is a proposal until Kish agrees to a stage. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Nothing here is a claim about model ability, generalization or training value.

Decisions from Kish, 2026-11-30 (thread): the v0.7 loop is the baseline and its checker is the reference (answers open question 1; the loop part changed on 2026-12-29, see below). OR-Tools and HiGHS are wanted as solver tools wherever a task is an optimization (answers questions 2 and 3: advisor arm yes; the solver-alone reference policy stays as in 8.3). A forecasting tool is wanted too; the model research is in 8.8.
Forecasting back ends agreed: moving average, ETS, STL, Chronos-2 and Timestral (8.8). Advisor mode agreed in principle (5.20). Pi (5.21): first recommended as design to borrow only. Superseded on 2026-12-29, see below.
Added 2026-12-08 at the request of Kish: a Meta-Harness optimization loop with held-out sets and per-round cost caps (9.6).
**Changed 2026-12-29 by Kish: build on Pi, do not build our own harness, and no plain Python loop, where something exists. Runtime chosen: stock Pi (the coding agent) now, Pi Durable to be revisited for S02 to S04 (answer relayed from Kish's board).** Code mode, bash, verification, memory, compaction, retries, input and output checks, plan, decomposition, skills, hooks, MCP and the advisor model are all wanted. 5.21 now says, for each, what stock Pi and Pi Durable provide, which maintained package or example we would reuse, where we must write our own code and why, and how it connects to the Python world, checker and replay, the money rules and the sandbox. 5.22 keeps DeepSeek Harness and stock Pi as comparison arms. Pi Durable's own source and a small crash-and-resume test support this (5.21). The older text in sections 5.1 to 5.20, 6, 7 and 12 was written for our own loop; where it conflicts with 5.21, 5.21 wins, and the notes at the start of sections 4, 5, 6 and 12 say what changes.

Sources: the brainstorm in the project thread, a summary of the paper "Language Model Harnesses can be Compositional Generalizers" (arXiv 2611.28298) that Kish attached, and the repository as of 2026-11-30 (`vision.md`, `CLAUDE.md`, `docs/eval19-v5-plan.md`, `src/supplychainworld/agent_runner_v7.py`, `llm_adapter_v2.py`). I read the paper only through that summary, not the full text. I read the code but did not run it for this document.

## 1. The short version

A harness is the software around a model: what it sees each turn, what tools it can use, what is remembered, and what is checked. Today ours is thin. This document proposes a richer one for v0.8, built from small parts that can each be turned on or off.

Three things make this worth doing, and one thing makes it risky.

1. Supply chain work repeats a few small decisions (read the situation, compare options, buy or wait, produce or hold, move to the next day). A harness that hands the model one small decision at a time may do better than one that hands over the whole history.
2. The same small decisions can be turned into mini practice worlds with their own checker. That is cheap, and it is a plausible source of training data later.
3. Supply chain has well-known tools of its own (inventory formulas, forecasts, optimization solvers, what-if simulation). A supply-chain-specific harness should offer them.

The risk is the measurement. If the harness or a solver does the thinking, a good score measures our harness, not the model. So the rule for the whole design is:

**Every part is a switch, the world and the checker never change, and every harness setting is compared against the bare baseline (Pi bare, section 5.21) on the same fixtures, with the v0.7 loop run beside it as a bridge arm. A result is always reported as "model plus these switches", never as "the model".**

One more honest point, because it changes the order of work. S01 runs only 5 to 10 simulated days. The model's context is already small there (8 recent exchanges plus the changes-only views). The parts of a harness that help most on long tasks, like memory and compaction, probably cannot show a gain on S01. They need the longer scenarios (S02 to S04), which are not built. So what v0.8 can honestly test on S01 is the plumbing, the switch method, and the parts that help short tasks (tools, checks, calculators, solvers). Section 12 puts the order of work around this.

## 2. Plain-language glossary

| Word | Meaning here |
|---|---|
| Harness | The code around the model. It builds each prompt, runs tools, keeps records, and decides when to stop. |
| Bare loop | Today's setup: one model, a fixed prompt, six tools, one tool call per turn. The v0.7 baseline. |
| State record | A structured record the harness keeps (day, stock, open orders, budget, penalties so far). The model does not have to remember it. |
| Manager | Harness code (not the model) that decides which small decision is due and asks the model only that. |
| Skill | A short how-to note the harness loads only when it applies, such as "handling a supplier delay". |
| Hook | Fixed code that runs at set moments without the model: before an action, after an action, at day end, on an error. |
| Code mode | The model writes a small program that calls the tools, instead of making one tool call per turn. |
| Switch | One setting that turns a part on or off, recorded in every run. |
| Arm | One combination of switch settings that we run and score. |
| Solver | A program that finds a best answer to a math model of the problem (for example linear or mixed-integer programming). |
| Surrogate world | A tiny practice world for one decision, with its own checker. |

## 3. Where we start: today's loop (the v0.7 reference)

Update 2026-12-29: the harness will be built on stock Pi (5.21), so v0.7 is now the historical reference and the bridge arm, not the loop that all switches off must reproduce. The description below is still how v0.7 works.

This is what I read in the repository. Step 1 of the build (section 12) is to write it down formally and freeze it, with a test that pins it. Until then treat this as my reading, not a pinned fact.

- One model, one episode at a time, over a horizon of 5 or 10 simulated days.
- Six tools: `read_state`, `read_recovery_offers`, `read_scorecard`, `commit_recovery`, `release_production`, `advance_day`.
- One tool call per model turn, in JSON. A fixed system prompt contains the stated rules.
- The first message is the complete view. Later messages carry only what changed (changes-only observations). The harness keeps the complete view and replaces the oldest kept message when its rolling window of 8 exchanges drops old ones.
- The world refuses an action that breaks a rule and returns the reason. There is a cap on attempts per day and in total.
- A length-aware adapter handles replies cut off at the output cap (a nudge, then a doubled `max_tokens`, then a `truncated` stop).
- The runner records every action and every observation shown to the model. The independent checker (`dynamic_verifier_v7`) grades the recorded run, and the run is replayed on a fresh world and scanned for leaks. A simulator pass flag is never trusted.
- Langfuse tracing is off by default. The private run files are the record of truth.
- Money rules: OpenRouter free models only at USD 0, Sarvam only through its own adapter with a hard cap of INR 10000.

What the bare loop does not have: a plan, a manager, a harness-owned state record beyond the view, skills, hooks beyond the world's own refusals, memory beyond the window, reflection, sub-agents, code mode, workspace tools, domain calculators, solvers, durable checkpoints per day, or a cost cap per run beyond the global ones.

The v0.7 six-model rerun (eval19-5) is the baseline for this work. This document does not touch it.

## 4. Ground rules for every part

These apply to every component below. Each is also a test (section 11).

1. **The world and the checker stay untouched.** New code lives beside the old (`harness_*`). Earlier versions, fixtures and evidence are never edited.
2. **Every part is a switch, off by default.** With every switch off, the harness is "Pi bare": stock Pi with only the six world tools, our fixed system prompt, and every extension, skill, context file and built-in file or shell tool off (5.21). A test pins that configuration by hash. The v0.7 loop cannot be reproduced exactly inside Pi, so v0.7 is run beside it as a bridge arm and the difference is reported, not hidden.
3. **The harness sees only what the agent could see.** No hidden scenario parameters, no answer keys, no sealed benchmark data, no future events, in any prompt, note, summary, skill, sub-agent message, workspace file, solver input or trace. Every new view gets its own no-leak test.
4. **The checker still grades the actions that actually happened.** A hook must not hide model mistakes from the score. If a pre-check blocks a bad action before the world sees it, the blocked attempt is counted and reported as its own number, so "invalid actions" does not quietly drop to zero because the harness fixed them.
5. **Results are never blended.** As in eval19-5, report on-time orders, penalties, cancelled value, unit days late and cost separately, plus the harness numbers (calls per episode, blocked attempts, retries, tokens, cost). USD and INR are never mixed.
6. **Every arm is pre-registered.** The switch settings, the fixtures and the repeat count are written in a plan file, hashed, and committed before any model call, as eval19-5 does. A plan committed after a call is not a pre-registration.
7. **Money rules stand.** OpenRouter free only, USD 0. Sarvam only through `sarvam_adapter`, INR 10000 hard cap per run, stated in the committed plan before any call. Extra model calls from a manager or sub-agents are counted in that cap. No other paid calls, no credentials in logs or commits.
8. **Provisional means provisional.** Any harness number (calls per day, retry limit, window size) is a starting value, not a finding.

## 5. The parts of the harness

Note (2026-12-29): sections 5.1 to 5.20 describe each part in general. Section 5.21 says which of them stock Pi provides, which only get hook points, and which we write. Read 5.21 first.

For each part: what it is, what it would look like on S01, the switch, and the risk to the measurement. S01's recurring decisions are: read what changed, decide whether to buy a recovery lot (which offer, how many), decide how many units to release into production, and advance the day.

### 5.1 Plan

What: at the start, and again on a schedule (for example weekly or after a big event), the model writes a short plan from the goal and the current state. Targets, main risks, which suppliers or orders to watch. The harness stores it and includes it in later prompts.

On S01: "Order A is 3 days late and carries a penalty cap. Watch alternate supplier offers. Keep spend under the budget."

Switch: `plan` = off, start only, start plus weekly.

Risk: a plan helps only if later calls use it. Measure whether the actions follow the plan, not only whether a plan exists. On a 5-day horizon a weekly replan never fires.

### 5.2 State record (working memory)

What: a structured record the harness owns: day, stock, open orders, supplier status, budget, penalties so far. The world already tracks most of this and the harness already keeps the complete view. The change is that the record is built from the harness's own updates after each action, and each prompt gets the relevant slice of it.

Switch: `state_record` = off, on.

Risk: it must match what the world shows. A test compares the record to the complete view after every step, on generated action sequences. A record that drifts from the world is worse than none.

### 5.3 Manager and decomposition

What: each day the manager looks at the state and decides which decisions are due ("check incoming delay", "decide recovery purchase", "decide production release", "advance"). Each becomes its own small model call with only the facts it needs, and the answer is written back to the state record. This is the paper's core idea: the model sees a small, familiar question even when the whole task is new.

Switch: `manager` = off, on. The decision list is data, not model output, and is fixed per scenario family.

Risk, the biggest one in this document: the manager encodes domain knowledge. Deciding that "check incoming delay" is due today is itself a supply chain judgment. If the harness does that, a high score partly measures the harness author. So we score the bare loop and the manager side by side, and we state which decisions the manager made.

### 5.4 Tools

What: the actions the model can take, each with a clear description and a strict input format. The six S01 tools exist. The review for v0.8 is: names that say what they do, descriptions that state the rule and the unit, schemas that refuse impossible input (v0.7 already offers no quantity below 1), and examples of a good call.

Switch: `tool_set` = v0.7 tools, v0.8 tools. Keep the action semantics the same, so the same checker applies. A tool change that changes what an action means is a new world version, not a harness change, and is out of scope here.

Risk: rewording descriptions can change scores a lot (the v0.6 to v0.7 findings show this). Treat a description change as its own arm.

### 5.5 Tool output shaping

What: trim and format what tools return so a big result does not flood the context. Changes-only observations already do part of this.

Switch: `output_shaping` = v0.7 format, trimmed.

Risk: trimming can remove a fact the model needed. The test is that every fact the checker or a rule depends on is still shown somewhere the model can reach (by `read_state` at least).

### 5.6 Skills

What: reusable how-to notes loaded only when they apply, for example "handling a supplier delay" or "reading the penalty rules" (S01.3 is already flagged as untested for whether models read rules correctly). This is the main way to add supply chain know-how without growing the prompt.

Switch: `skills` = off, on. Each skill is a small file with a name, a one-line "use when", and a body.

Risk: a skill that says what to do is advice, and good advice moves the score. A skill must carry method and rules, not the answer to a fixture. Skills are written without looking at the sealed set, and a test scans them for fixture-specific numbers.

### 5.7 Hooks

What: fixed code at set moments, with no model involved.

| Moment | What it does |
|---|---|
| Before an action | Check budget, caps, supplier limits and the stated rules. Block a bad action and return the reason. |
| After an action | Update the state record, log the event. |
| End of day | Log and summarise, flag drift from the plan. |
| On an error | Retry, repair or stop, by a fixed rule. |

Switch: `hooks_before` = off, on (with a retry limit of 0, 1 or 2); `hooks_after`, `hooks_day_end`, `hooks_error` each off or on.

Risk: see rule 4 in section 4. A before-action check is a kind of help. It can raise the visible score by hiding errors. Report blocked attempts, and score it as an arm.

### 5.8 Verification and repair

What: the before-action hook, plus an end-of-day check that compares what happened with the plan and flags drift. The world's own checker still marks the run at the end, separately and independently. The harness check never replaces it, and the checker never imports harness code (the AST independence test stays).

Switch: part of the hooks switches plus `repair_retries` = 0, 1, 2.

Note: the v0.7 world already refuses rule-breaking actions with a reason and caps attempts. So the new part is catching things earlier and counting them separately, not inventing refusal.

### 5.9 Memory

Two kinds.

- Working memory is the state record (5.2).
- Notes memory is a file the model writes to, such as "Supplier B has been late twice".

Switch: `notes` = off, on. `notes_scope` = this episode only. Notes never carry between episodes in any benchmark arm, because that would let one episode teach the next and would let notes leak across fixtures. A cross-episode memory arm could exist as a separate research arm that is never used for sealed evaluation.

Risk: notes are written by the model, so they can hold wrong beliefs. Log them in full.

### 5.10 Compaction

What: when the history gets long, swap old days for a summary and keep the state record and notes in full.

Switch: `history` = full, last N exchanges (today's 8 is one setting), running summary.

Risk: S01 is too short for this to matter (section 1). Build the switch because the mechanism is needed for S02 to S04, but do not expect a score change on S01, and do not read a null result on S01 as "compaction does not help".

### 5.11 Context budget

What: each model call gets a fixed package and nothing else: task, relevant state, any skill that applies, recent notes, and the plan. The package is recorded for every call so a reader can see exactly what the model saw.

Switch: `context_package` = v0.7 prompt, v0.8 package. This is the part that makes the no-leak test possible, because the whole prompt is built in one place.

### 5.12 Sub-agents

What: a separate helper for one job, such as "analyse the supplier history", so the main agent's context stays clean. The helper gets only the facts the main agent could see, and returns a short answer.

Switch: `subagents` = off, on, with a limit on helper calls per day.

Risk: each helper is more model calls, which count against the Sarvam cap and the free-model request limits. On a 5-day scenario a helper is likely overhead. Low priority on S01.

### 5.13 Reflection

What: after a bad outcome (a late order, a refused action, a penalty), the agent writes down what went wrong and the note is kept for later days.

Switch: `reflection` = off, on.

Risk: on a short horizon there are few later days to benefit. Also reflection is another model call, and it can invent a wrong cause. Log it in full.

### 5.14 Limits

What: a cap on steps, tokens and cost per run, plus clear rules for when a run ends. Existing caps (attempts per day and total, request caps per route, the breaker on repeated 429 or 403) stay. New: a per-episode token and call budget, and a stop reason recorded when it triggers.

Switch: `limits` values are part of the pre-registered plan, not tuned afterwards.

### 5.15 Error recovery

What: fixed rules for a broken tool call, a timeout or nonsense output: retry, repair or stop. Today unparsable tool arguments are sent to the runner as `{"unparsed_arguments": text}`, refused, and the model is told. The length-aware adapter handles cut replies. v0.8 writes these rules in one table so each failure type has one stated response.

### 5.16 Durable runs (checkpoint and resume)

What: save a checkpoint after every simulated day so a crash or a rate limit resumes instead of restarting. This matters now because the throttle (at least 3.5 seconds between requests) makes a full run take hours.

Note (2026-12-29): stock Pi gives session files and resume, not atomic tool-call recovery. The world's idempotency key (5.21) gives at-most-once actions, and the day-level rule below is ours. Atomic resume is the reason to revisit Pi Durable for S02 to S04.

Rule: a resumed run must produce the same record as an uninterrupted run would have, for a deterministic model stub. That is a property test. A checkpoint holds only what the agent could see plus harness state, never hidden scenario data.

Note: eval19-5 already resumes at the episode level. This adds the day level inside an episode.

### 5.17 Permissions

What: which tools are allowed in which mode, enforced by code rather than by the prompt. The runner already takes a `granted` set (`read`, `commit`, `advance`). v0.8 extends the same idea to the new tools (workspace, solver, what-if). A model that asks for a tool it does not have gets a typed refusal and nothing changes.

### 5.18 Tracing

What: every plan, call, hook and fix is logged. Langfuse partly covers this and stays off by default (`SCW_LANGFUSE=1`). The run files remain the record of truth. New: the full context package per call, the switch settings, and hook decisions. Never send keys, hidden scenario details or sealed data. This log is also where later training data would come from, subject to the admission rules and each provider's terms.

### 5.19 Fixed seeds and replay

What: the same run gives the same world, so harness comparisons are fair. The world is already seeded. Model calls are not deterministic, so replay of a recorded run replays the recorded model outputs against a fresh world and checks the state matches. v0.8 adds the harness decisions (manager choices, hook results, code mode scripts) to the record so replay covers them too.

### 5.20 Advisor mode (ask a stronger model for help)

Added by Kish, 2026-11-30: when the main model is stuck, it can ask a stronger model for help, for example a GLM 5 class model.

How it works:

- A new tool, `ask_advisor`, lets the main model send a short question. The harness builds the advisor's prompt from the same context package as the main model (5.11), so the advisor sees only what the agent could see. The advisor replies with advice in words. It does not act. The main model reads the advice and acts through the normal tools, so every action is still the main model's and the checker grades it as before.
- Optionally the harness can offer the advisor on its own when the model looks stuck. A fixed, written rule defines stuck (for example: several refused attempts in one day, a cut-off reply with no tool call, or the same refused action repeated). The definition goes in the pre-registered plan, not tuned afterwards.
- Limits: a cap on advisor calls per day and per episode, and a stated token cap per call.

Switch: `advisor` = off, on request only, on request or when stuck. `advisor_model` is part of the plan.

Money and routes (important):

- The advisor must run on a route the project allows. OpenRouter is free models only at USD 0. Sarvam is allowed only through `sarvam_adapter` with the shared INR 10000 hard cap and reserve-before-send. The roster today has `glm5.3-flash` on Sarvam. A bigger GLM 5 model is only usable if Sarvam offers it and its price is added to the pinned price table. I have not checked that. Any other paid advisor needs Kish's explicit approval and a change to the money rules.
- Advisor calls count against the same cap and request limits as the main model, reserved at worst case before sending. A call that does not fit is refused, and the main model is told no advice is available.

Measurement risk: when the advisor supplies the answer, the score measures main model plus advisor, and a strong advisor can lift a weak model a lot. So:

- Report the number of advisor calls, the advice text, and whether the next action followed it. Report results with and without the advisor, side by side.
- An episode where the advisor decided the key action is labelled that way, not credited to the main model.
- Be careful when the advisor model is also in the roster as a main model. Comparing it with its own helper arm is a separate question from comparing it with others.
- Replay uses the recorded advice, never a fresh advisor call, so a replay is exact and costs nothing.

Tests: advisor prompt contains no field outside the visible view (no leak); call caps hold under fuzzed requests; over-budget and refused calls leave state unchanged; with the switch off the run equals v0.7; advice text with injected instructions cannot change the tool set or the limits.

Build position: after the manager and hooks (stage 4), because "stuck" is easiest to define once hooks count refused attempts. It spends money, so its PR goes to Kish.

### 5.21 Stock Pi is the base, Pi Durable to be revisited (Kish, 2026-12-29)

Kish decided on 2026-12-29: do not build our own harness, and not a plain Python loop, where something exists. Start from Pi and write our own code only where nothing maintained exists. His first words were "use Pi Durable"; on the same day I found that Pi has two runtimes whose extensions do not cross, so a choice between them was needed. Kish chose stock Pi now, with Pi Durable to be revisited for S02 to S04 (answer relayed from his board; it covers only the runtime choice, not merging PR #56, starting the build, or using any add-on package before its source review). This section replaces my earlier recommendation (keep our Python loop, borrow Pi's design). The earlier text said the Pi Durable README did not show checkpoints and resume. That was a stale or partial page. I have now read the source.

**What I checked, on 2026-12-29.**

- I cloned `github.com/earendil-works/pi` at commit `d5c6ac0` (2026-12-28) and read the `packages/durable` README (about 1,200 lines), parts of its spec, the `ai`, `mcp`, `codemode` and `env` packages, the security guide, the Pi Roam app (a full application built on Durable), and the example list (49 examples).
- The npm package `@earendil-works/pi-durable` is at 1.12.0 (published 2026-12-25), MIT licence, Node 22.19 or newer. Pi Roam pins the same 1.12.0 for durable, codemode, env and mcp.
- I ran one small spike (not committed, not a benchmark, no real model). A local HTTP server that stands in for our Python adapter answered as an OpenAI-compatible model. Pi Durable was pointed at it as a custom provider. The model asked for a tool `place_order`, the tool wrote a line to a file and then the process was killed with `kill -9`. After a restart on the same SQLite file, the run finished, the file still had exactly one line (the order was not placed twice), and the stand-in server saw exactly the two model requests (the one before the crash, and the one after). So three claims I most needed are confirmed on the real package: a crash mid-tool does not repeat the tool, resume works from the stored state, and every model call can go through an endpoint we control.
- Not checked: whether the Node process makes any other network call by itself (for example for a model catalog) when only a custom provider is used. That needs a test with outbound network blocked.
- The maker marks the package **Experimental: the API changes without notice between releases.** That is the main risk and is handled below.

**What Pi Durable is, as it stands.** A TypeScript library, not an app. Everything (conversation, model turns, tool calls, your own state) is committed to storage (SQLite, JSONL or memory) before it is shown. A run that dies is picked up where it stopped. A model request cut off by a crash counts as a failed attempt and is retried. A tool call is not repeated after a crash unless the tool is marked safe to replay, and a crash loop ends after `restartLimit` tries (default 5). Tasks are state machines that checkpoint each step and can sleep, wait for other tasks, or wait for a signal (for example a person's answer) without holding a process. Behaviour is added through named extensions (tools, prompt sections, hooks, wrappers, tasks) that a conversation selects, which is the same shape as our "every part is a switch".

**Two Pi runtimes, and why it matters (found 2026-12-29).** "Pi" is two things in the same repository, and extensions do not cross between them.

- **Stock Pi, the coding agent** (`@earendil-works/pi-coding-agent`). A finished command-line program with an extension API, Agent Skills, built-in MCP support, a built-in `codemode` tool, compaction, session files, and a headless mode (`--print`, `--mode json`, and `--mode rpc`, a JSON-lines protocol over stdin and stdout) plus a TypeScript SDK. It has a package system (`pi install npm:...`) with a public gallery, and a few dozen community packages. It does not run on Durable.
- **Pi Durable** (`@earendil-works/pi-durable`). A library for crash-safe agents. It has its own, different extension API (`defineExtension`), and none of the stock Pi packages load into it. It ships no skills loader, no MCP bridge and no plan mode, only examples. Pi Roam, a full app, is built on it.

So "use Pi Durable and also reuse the Pi ecosystem" is not possible as stated: the ecosystem is stock Pi's. Section 5.21 therefore compares both; Kish chose stock Pi.

**Spike on stock Pi (2026-12-29, local, not committed).** I installed the published stock Pi package and ran it headless with `--print --offline --no-extensions --no-skills --no-context-files --no-session --tools read` against the same local stand-in server, through a `models.json` custom provider with a dummy key. It answered, the stand-in saw exactly one request, the request carried only the `read` tool, and the system prompt was exactly our text plus two lines Pi adds (the model name and the working directory). So the model path can be pointed at our shim and the extras can be switched off. Not tested: crash recovery of stock Pi, tools, or any extension.

**Reuse map, item by item.** "Custom" means code we write and maintain; the reason is given where it is needed. Maintainers and licences of the third-party packages are in the next table.

| Item | Stock Pi (coding agent) | Pi Durable | Decision |
|---|---|---|---|
| Skills | **Built in.** Agent Skills specification (`SKILL.md` with name and description), loaded on demand; `--skill`, `--no-skills`. | Not present. | **Reuse stock Pi's.** We write only the skill content, which is domain knowledge by nature. On Durable we would write a loader (custom). |
| MCP | **Built in** (`builtin:mcp`, `registerMcpServer`, per-server tool exposure, `tool_search`). | Client library only, no bridge. | **Reuse stock Pi's.** No third-party MCP adapter is needed. |
| Code mode | **Built in** `codemode` tool (QuickJS in WebAssembly, only injected tools). | **Built in**, plus journaled replay after a crash. | Reuse whichever runtime we pick. |
| Bash, read, write, edit | **Built in.** Isolation is ours (container). | **Built in**, same. | Reuse; isolation custom (it is our data, so only we can do it). |
| Compaction | **Built in** (thresholds, hooks, `ctx.compact()`; example `custom-compaction`). Community `@sting8k/pi-vcc` is an algorithmic compactor with no extra model call. | **Built in**, with per-model overrides. | **Reuse built in.** pi-vcc is a candidate arm, not a need on S01. |
| Retries | **Built in** (`retry.maxRetries`, backoff, provider timeouts). | **Built in**, plus crash-loop limits. | Reuse. Only the "repair after an invalid action" policy is custom (it is our world's rule). |
| Hooks and input and output checks | **Built in events:** `input`, `context`, `before_provider_request`, `tool_call` (block or rewrite), `tool_result` (replace), `agent_end`. | **Built in hook points** (`beforeTool`, `afterTool`, `afterRun`, `onYield` and more). | Reuse the hook points. The rules (domain pre-checks, counting blocked attempts) are custom because they are our world's rules. |
| Plan | Example `plan-mode` (read-only mode, extracts numbered steps, tracks progress) and the community `@juicesharp/rpiv-todo` and `@plannotator/pi-extension`. | Example 26 only. | **Reuse the stock Pi example or todo package**, after a source review. Plan format for S01 is a few lines of prompt. |
| Decomposition and manager | Example `subagent` (isolated child processes, chains scout, planner, worker) and the community `pi-subagents`, `@tintinweb/pi-subagents` and `pi-extensible-workflows` (deterministic multi-agent workflows). | Subagent and child-task mechanism, examples only. | **Reuse a subagent package or the example.** The manager's decision list is S01 content (custom) because no package knows what a supply chain decision is. |
| Advisor model | Community `pi-advisor-flow` (MIT): an Executor and an Advisor model, `ask_advisor` tool, gates (before plan, repeated failures, completion), loop detection, per-model whitelists, a limit on calls. | Parts only. | **Candidate to reuse**, after a source review. It matches 5.20 closely. Risks below. Fallback: a small custom tool. |
| Permissions | **Hook only.** Examples `permission-gate`, `protected-paths`; community `@gotgenes/pi-permission-system`. Pi's own guide says there is no permission system and that safety comes from isolation. | Hook only. | Reuse hooks and an example. Isolation, not a package, is the real control. |
| Verification | Hooks (`agent_end`, `tool_result`), plus examples. | `afterRun` and `onYield` tasks, examples 32 and 45. | The in-loop check is custom (it runs our visible-state rules). The independent checker stays outside the loop, never in it. |
| Memory | Community `pi-memory` (cross-session markdown notes) and `pi-optchat`. | Documents and code mode `store` and `load`. | **Do not use a cross-session memory package for benchmarks.** Cross-episode memory is off (open question 4). In-episode notes use the todo package or session entries. Custom only if the notes need our format. |
| Checkpoints, at-most-once tools | Session files with resume (`--continue`, `--session`). No atomic tool-call recovery documented. | **Built in, tested.** | See the runtime choice. Our world's idempotency keys give at-most-once either way. |
| Tracing | Session JSONL, `--mode json` events, community `@langchain/langsmith-pi-extension`. | Content-free telemetry spans. | Our own run files stay the record. |

**Third-party packages considered** (npm metadata and README read on 2026-12-29; I did not read their source, so none is approved yet).

| Package | For | Licence | Maintainer and activity | Flags |
|---|---|---|---|---|
| `pi-advisor-flow` 0.19.1 | Advisor | MIT | One individual; created 2026-07, updated 2026-12-28 | Has `preinstall` and `prepare` scripts (a Bun version check and husky). About 47,000 lines including tests. Peer-depends on Pi's terminal UI package. |
| `pi-subagents` 0.91.0 | Decomposition | MIT | One individual; updated 2026-12-20 | About 205,000 lines (large, includes tests). |
| `@tintinweb/pi-subagents` 0.27.0 | Decomposition | MIT | One individual; updated 2026-12-13 | Not inspected. |
| `pi-extensible-workflows` 6.4.0 | Workflows | MIT | One individual; updated 2026-11-16 | About 85,000 lines. |
| `@gotgenes/pi-permission-system` 58.1.1 | Permissions | MIT | One individual; updated 2026-12-27 | About 41,000 lines, uses a bash parser. |
| `@sting8k/pi-vcc` 0.13.2 | Compaction | MIT | One individual; updated 2026-12-24 | About 6,000 lines, no install scripts. |
| `@juicesharp/rpiv-todo` 2.16.0 | Plan, todos | MIT | One individual; updated 2026-11-26 | About 2,000 lines, depends on two sibling packages. |
| `@howaboua/pi-better-skills-tool` 0.0.20 | Skills | MIT | One individual; updated 2026-12-23 | Not needed: stock Pi has skills. |
| `pi-memory` 0.4.2 | Memory | MIT | One individual; updated 2026-08-11 | Has a `postinstall` script. Cross-session, so off in benchmarks. |
| `pi-mcp-adapter` 7.0.1 | MCP | MIT | One individual; updated 2026-11-04 | Not needed: stock Pi has MCP. |

All are MIT (one is MIT or Apache-2.0), all by single maintainers, all updated within the last two months except pi-memory. Pi's own security guide says extensions run with the full permissions of the Pi process and that package source must be reviewed before use. For a benchmark that is a real cost: every package is code we have to read, pin to an exact version, and run only inside the container. Several are written for an interactive terminal (peer dependency on Pi's terminal UI package), and I have not checked how they behave headless. The rule for each: read the source, pin the version, test it headless in the container, and keep it a switch. Where a package is large or has install scripts, prefer the small stock Pi example it grew from.

**Runtime choice.**

| | Stock Pi (coding agent) | Pi Durable |
|---|---|---|
| Reuse | Skills, MCP, code mode, compaction, hooks, plan and subagent examples and a package ecosystem, mostly without writing code | Code mode, bash, compaction, hooks, durability; skills, MCP bridge, plan and subagents are custom or ported from examples |
| Crash recovery | Resume the session file; a cut-off model call is repeated; our world's idempotency keys stop a repeated action | Atomic: tested, no repeated tool call, exact resume |
| Fit for a benchmark | Controls exist (`--system-prompt`, `--no-context-files`, `--no-extensions`, `--offline`, `--tools`), headless RPC. Built for coding, with a project-trust model and resource discovery to switch off | Library, deterministic, headless by nature |
| Main risk | Product-style defaults to switch off one by one; exactness after a crash weaker | Experimental API; most batteries to write |

**Decision (Kish, 2026-12-29): stock Pi now, revisit Pi Durable later.** The harness runs on stock Pi, driven headless over RPC (`pi --mode rpc`) from the Python runner. Reasons: the list Kish gave is nearly all built in or has a maintained package or example for stock Pi, while Durable would leave skills, MCP, plan, decomposition, permissions and advisor for us to write or port. Crash safety is the one thing Durable does better; for S01 episodes of 5 to 10 days our world's idempotency keys and our existing episode-level resume cover most of it. **Revisit trigger:** if S02 to S04 have long episodes where a crash mid-run costs too much, or if stock Pi's resume is shown to repeat or lose work, compare Pi Durable then. The world server, the model shim and the isolation below are runtime-neutral and carry over unchanged. Pi Durable is also kept as a possible later comparison arm.

**How it connects to our Python world, checker and replay.**

1. Stock Pi is Node.js and TypeScript (Node 22.19 or newer). Our world, runner, checker and replay stay Python. The Python runner starts one `pi --mode rpc` process per episode (a JSON-lines protocol over stdin and stdout) and sends the prompt and commands. The two meet at the six tools. Cleanest option: the Python world runs as an MCP server over stdio, and Pi's built-in MCP support plugs its tools in (`pi -ne -e builtin:mcp`, with Pi's other tools off). I prefer MCP, because then the same world can also be used by any other harness (DeepSeek Harness, Pi Durable) as a comparison arm without new work.
2. **The Python side writes the record.** Every action and every observation is recorded by the Python world, in our format, as today. The independent checker and replay read only that record and never Pi's transcript. Pi's session file is the harness's own memory for resuming, not evidence.
3. **Each commitment carries an idempotency key, the world's own `action_id`** (corrected 2026-12-29, issue #101). The first draft said the key would be Pi's tool call id. Checked on Pi 1.12.0: Pi's MCP client does not send its tool call id to the server, so that key does not exist at the world. The v0.7 `commit_recovery` already has an optional `action_id`; the world server (`world_mcp_v7.py`) answers a repeat of a used id with the first answer and applies nothing. After a kill, Pi shows the model "No result provided" for a call without a stored result, and a careful model asks again, so this matters. **Gap, closed in issue #108 (Kish: new version):** in v0.7 `advance_day`, `release_production` and id-less commits have no key. World v0.8 (`world_mcp_v8.py`, `tool_set=v0.8`) adds an optional `action_id` to all three action tools; same call and id returns the first answer, same id on a different call is refused. The world is rebuilt after a crash by replaying its journal of applied calls.
4. **Switches become command-line and settings choices.** One arm is one list: the extensions loaded with `-e` (exact versions), skills (`--skill`), the tool list (`--tools`), the system prompt file, and the settings file, hashed with the Pi version into the run record. All off is "Pi bare": `--no-extensions` (except `builtin:mcp`), `--no-skills`, `--no-context-files`, `--no-prompt-templates`, `--no-approve`, `--offline`, `--no-session` or a fixed session directory, our `--system-prompt`, and the world tools only. Pi adds two lines to the system prompt (the model name and the working directory); we use a neutral working directory and record the exact system prompt a request carries.

**How model calls stay inside the money rules.** Pi's model layer lets us define a custom provider with any OpenAI-compatible base URL (the spike did this). The plan:

- Our Python adapters (`llm_adapter` with the free-only guard, `sarvam_adapter` with reserve-before-send and the INR 10000 cap) run as a small local HTTP shim. Pi's custom provider points at the shim. Every request from Pi, including compaction summaries, advisor calls and sub-agents, goes through it. Pi never holds a real API key (it gets a dummy one). Keys exist only in the Python process.
- The shim refuses any model that is not on the plan's list, refuses to start a call that would pass the cap, and counts every call, retry and repair against the run. Pi's own cost numbers are for information only.
- The shim also lets us keep the length-aware behaviour of the v0.7 adapter (nudge, doubled `max_tokens`, `truncated`) outside Pi.
- Open risk: some of our free models may not support native tool calling, which Pi's catalog assumes. The shim can translate between native tool calls and our JSON-in-text format, but that translation must be tested per model before it is trusted.
- Checked once: with `--offline` and a `models.json` custom provider, Pi sent its request only to the stand-in server. Still to check before any live run: with outbound network blocked except the shim, the process makes no other calls.

**How bash stays away from hidden scenario data.** Pi says plainly that it has no permission system and runs with the permissions of whoever started it, and that safety comes from isolation. So:

- The Pi process runs inside a container with no secrets, no network except the shim, and read access only to a scratch folder and a copy of the agent-visible state. This is the Harbor sandbox (epic #90).
- Fixtures, the checker, answer keys, other episodes and run records live in the Python world process, in a different container or process. The agent reaches it only through the six tools.
- Pi's `bash` runs inside that container, never on the host. Pi's own guide says the safe choice is to run all of Pi inside the container or virtual machine, and that its built-in tools alone inside the boundary is a narrower form of isolation. We follow the first.
- `workspace` stays a switch that is off by default, and the tool list (`--tools`) leaves bash and the file tools out unless it is on; a `tool_call` hook blocks them as a second guard. Files written in the workspace are kept, hashed and scanned for leaks, as in section 7.

**Changes this makes to the plan.**

1. **The v0.7 loop is not part of the new harness, and the baseline changes.** Our rule was "all switches off reproduces v0.7 exactly". That cannot hold when the loop is Pi's: Pi builds its own prompt, history and tool-call format. The new rule: the baseline is **Pi bare** (stock Pi with only the six world tools, our fixed system prompt text, and no extension, skill or context file). The v0.7 six-model results stay as a historical reference, and a bridge arm runs v0.7 and Pi bare on the same fixtures and models so we can see how far apart they are. A "v0.7 compatibility" extension (the same system prompt, a changes-only context and an 8-exchange window through the `context` hook) is possible, but exact equality is not guaranteed, so that test becomes statistical, not exact. This changes an earlier decision by Kish (v0.7 as the baseline) and needs his confirmation. The checker `dynamic_verifier_v7` and the S01 world are unchanged.
2. **A second runtime.** Node 22.19 or newer, an npm lockfile, and CI that runs both Python and Node. Pi 1.12.0 is the version I read. CI and dependency changes are sensitive areas in `docs/merge-risk.md`: they go to Kish.
3. **A fast-moving dependency and third-party add-ons.** Pin the exact Pi version and commit the lockfile (stock Pi is at 1.12.0 and ships often). Upgrade only in its own PR, with the whole test suite rerun. A harness change between runs would break "same harness" comparisons, so the Pi version and every loaded package version go into every run's configuration hash. Third-party packages run with full permissions: each needs a source review before use and runs only inside the container.
4. **Crash recovery is weaker than Durable's.** Stock Pi resumes a session file, but a cut-off model call is repeated and its own docs do not promise atomic tool-call recovery. The world's idempotency keys (point 3 above) make a repeated action harmless. A property test kills Pi at random points and checks the world's state against an uninterrupted run. If that test fails, it is the trigger to revisit Pi Durable.

**The v0.7 loop and the eval19-5 results.** The v0.7 loop (`agent_runner_v7.py`, `llm_adapter_v2.py`) is not part of the new harness: nothing in the new harness imports, wraps or reuses its loop, prompt builder or window logic. It stays in the repository, untouched, as the historical reference. What the new harness does reuse from the repository is the world, the six tools' behaviour, the length-aware adapter logic (moved behind the model shim), the independent checker, replay and the leak scan.

Are the eval19-5 results enough as the old reference, so v0.7 need not be run again? For the record, yes: 60 episodes (6 models by 5 fixtures by 2 repeats) with the plan committed before any call, run records in `evidence/eval19-5/results/`, and the checker, replay and leak scan clean (`docs/eval19-5-findings/SUMMARY.md`). For a head-to-head against Pi bare, they are usable but thin, for three reasons: only 10 episodes per model; the summary itself reports split decisions in 11 of 24 repeat pairs, so run-to-run noise is large; and the free models may have changed since 2026-11-30. So: do not rerun v0.7 now. Use the eval19-5 records as the v0.7 side of the bridge arm, give the Pi bare side more repeats than two, and say plainly that the v0.7 side is older data. Rerun v0.7 only if the bridge shows a large gap that could be model drift, or if a model has changed. The cost is small (eval19-5 spent about INR 70 on Sarvam and USD 0 on OpenRouter), so a rerun is cheap if needed, but it still needs Kish's go and a committed plan.

**What I would call a blocker, and what is not.** Nothing I found blocks the plan. The serious risks are weaker crash recovery on stock Pi (tested by the kill test above), third-party extensions (review and pin), the baseline change above (Kish decides), and tool calling on our free models (test through the shim). If the model-call test fails for the free models, the fallback is the JSON-in-text translation in the shim, not abandoning Pi.

### 5.22 Other existing harnesses (DeepSeek Harness, Pi Durable) as comparison arms

Stock Pi is the base (5.21). Other existing harnesses are cheap to compare against once our world is an MCP server: they only need to connect to it. The arms are extras, never dependencies, and each needs the sandbox from stage 9, its own pre-registered plan and its own cost cap. Model calls must go through our shim (5.21), and its own file and shell tools are off, unless the arm is "with workspace".

**What I could find on DeepSeek Harness** (web pages read 2026-12-08; one tutorial is the main source, so treat this as unverified and read the maker's repository before relying on any of it):

- Maker and licence: DeepSeek AI, MIT licence, described as open source. A tutorial FAQ says it launched as a developer preview in August 2026; news pages tie it to the DeepSeek V4 Pro launch. The dates have not been checked against the maker's own page.
- Shape: Node.js, installed as an npm package. "Everything is a plugin": models, tools, interfaces and even the agent loop can be swapped. A browser UI, a Python SDK for scripts, and a headless mode are mentioned. Built-in tools include file read, search and edit, a shell, web search, a code mode and sub-agents.
- Models: DeepSeek by default. The tutorial reports other providers added through settings, including any OpenAI-compatible endpoint.
- Maturity: the maker's own FAQ says compatibility-breaking changes are expected. The tutorial author reports that the agent sometimes stopped mid-task, that plugin setup was hard, and that the documentation was thin.
- Not covered by anything I read: context handling, memory, hooks, sandboxing, durable resume, or an evaluation mode. It is likely tuned to DeepSeek models (my inference), so it is a fair arm mainly for the DeepSeek model in our list.

**Order.** DeepSeek Harness first, after a short session reading its repository for the things the tutorial skipped (it is reported to load Pi extensions through a bridge, which would let the same packages run in both; unverified). Pi Durable second, only when the revisit trigger in 5.21 fires. If a harness cannot route model calls through our shim, it does not run. Issue #74 covers them.

## 6. Code mode and programmatic tool calling

Note (2026-12-29): stock Pi has a `codemode` tool built in (a QuickJS sandbox compiled to WebAssembly; the sandbox has no Node APIs, file system, network or timers, and reaches the outside only through tools, `docs/codemode.md`). Pi Durable's version also journals tool results so a script resumes after a crash, which stock Pi's does not claim. The design below is still the list of risks and tests to apply to it. What we write is the tool list scripts may call, the escape tests and the equivalence test.

Kish asked for this explicitly. There are three ways a model can use tools, and they should be three settings of one switch, `loop_mode`.

| Setting | How it works | Status |
|---|---|---|
| `single_json` | One JSON tool call per model turn. | Today (v0.7). |
| `multi_json` | The model returns several JSON tool calls in one turn. The harness runs them in order and returns all results. | Simple to add. |
| `code` | The model writes a short program. The harness runs it in a restricted sandbox where the only things it can call are the allowed tools. Only what the program prints, plus any refusals, goes back to the model. | New. |

### Why code mode is attractive

- Fewer turns. A day that needs read, compare three offers, buy, release and advance can be one program instead of six turns. That cuts calls, time, and cost on the throttled routes.
- Loops and arithmetic. "Check every open order and total the lateness cost" is a loop and a sum. A program does it exactly. A model doing it in its head can slip.
- Less context. Intermediate results stay inside the program and never enter the prompt, which is what "tool output shaping" is trying to achieve anyway.

### Why it is risky

1. **Many actions at once.** A program can take many actions before the model sees any result. Rules must therefore be enforced at the tool boundary (the same world refusals and hooks), not in the prompt. Each tool call inside the program goes through the same runner and is recorded one by one, so the checker sees the same kind of record as today and does not change.
2. **Sandbox and leaks.** The program must run in a restricted interpreter with no file access, no network, no imports beyond a small allowed set, and limits on steps and time. It must not be able to reach the world object, the checker, fixtures or other episodes. Where a real sandbox is needed, this is the Harbor direction already planned. A no-leak test tries to read hidden state from inside a program (attribute walking, introspection, reading the filesystem) and must fail to reach any.
3. **Model ability.** Not every model in the roster writes reliable code. Sarvam and the free models may differ a lot. A drop in score under code mode may mean "this model writes poor code", which is a real finding but a different one from "code mode is worse".
4. **Replay.** The record must hold the program text and every tool call it made, with their order. Replay re-runs the calls against a fresh world. A program with randomness or a clock is refused, so replay is exact.
5. **Action budget.** The existing attempts-per-day cap applies per tool call, not per program, so a loop cannot exceed it. A program that hits the cap stops with a typed reason.

### Design for code mode

- The tools appear to the program as plain functions with the same names and argument rules as the JSON tools.
- Allowed: arithmetic, lists, dictionaries, loops, string formatting. Not allowed: imports, file or network access, threads, `eval`-style reflection.
- The program gets a step limit and a time limit. Exceeding either ends the program with a typed error, and state stays as the last successful call left it.
- What returns to the model: printed output (trimmed by output shaping), plus any refusals with reasons.
- Every program and every call is recorded, and the context package is recorded as in 5.11.

### What to test

Property: any program built from generated tool call sequences produces the same world state as the same calls made one by one in `single_json` mode. Fuzz: programs that try to escape, loop forever, allocate without limit, or call a tool that is not granted must end with a typed error and leave state unchanged. End to end: a whole episode in code mode through the real runner, checker and replay.

Code mode is a medium priority. It is the part most likely to change how the harness feels to a model, and the part with the most new risk, so it goes after the cheaper parts (section 12).

## 7. Workspace tools (bash, read, write, edit, grep)

Note (2026-12-29): `read`, `write`, `edit` and `bash` come with stock Pi and run with the permissions of the Pi process, so the container is the only boundary. The isolation plan is in 5.21 (container with no secrets, no network except the model shim, hidden data in a separate process). The rules below stand.

What: general tools that let the agent keep its own files and run its own maths, for example a Python forecast or a spreadsheet of orders. Real supply chain analysts do this, so it counts as real work.

The catch: a shell can also go looking for the hidden scenario, the fixtures, the checker or a previous run's answers. So workspace tools run only inside a sealed sandbox, with the answers kept outside it. This is where Harbor fits.

Switch: `workspace` = off, on. Two arms matter: "domain tools only" and "domain tools plus workspace". The difference between them is an interesting result in itself.

Rules:

- The sandbox holds only what the agent is allowed to see: its own scratch files and a copy of its visible state. No fixtures, no checker, no other episodes, no run records, no credentials, and no network.
- Files written in the workspace are part of the record (kept, hashed, and scanned for leaks).
- A workspace file never feeds the world directly. The only way to act is through a granted tool, so the checker still sees every action.
- Workspace tools overlap with code mode (a script in the workspace can call things). Treat them as one sandbox design, built once, so there is one set of escape tests.
- The sandbox is a switch because it changes the question from "can the model act well" to "can the model act well and do its own analysis".

Risk: this is the largest leak surface in the design. It should come after the sandbox work exists and has its own escape tests. Dependencies or container changes are sensitive areas in `docs/merge-risk.md` and go to Kish.

## 8. What a supply-chain-specific harness should add

This section answers Kish's question: what should we consider beyond a general agent harness, for example OR models.

The general parts above work for any agent. Supply chain has well-known tools that a practitioner reaches for. Offering them is realistic, and it also lets us ask a useful question: where does the model add value on top of the tools, and where do the tools do the work?

### 8.1 The menu

| Addition | What it is | S01 example | Level |
|---|---|---|---|
| Domain state schema | One agreed shape for items, locations, suppliers, orders, inventory, commitments, calendars and costs, shared by all scenarios. | Today's S01 state, written down as a schema so S02 to S04 reuse it. | Plumbing |
| Calendar and lead-time handling | Tools that answer "if I order today from this supplier, when does it arrive, given its lead time, cut-off and working days?" | Arrival day for each recovery offer. | Calculator |
| Inventory policy calculators | Safety stock, reorder point, economic order quantity (EOQ), days of cover, coverage against a demand rate. | "How many units are short by day 7?" | Calculator |
| Cost and penalty calculators | Arithmetic on visible terms: lateness cost per day, penalty cap, premium cost. v0.7 already shows a lateness line. | Total cost of a late order with the cap applied. | Calculator |
| Forecasting | Simple, transparent forecasts of demand or lead time from visible history (moving average, exponential smoothing). | Expected delay from visible supplier history. | Advisor |
| What-if simulation | Run a candidate plan on a copy of the visible state and report the outcome, without touching the real world. | "If I buy 40 units from offer B today, what is my shortage on day 8?" | Advisor |
| OR models and solvers | A linear or mixed-integer model of the choice (how much to buy from each source, how much to produce each day) solved to optimality, for example with OR-Tools or HiGHS. | Choose lot sizes across offers under a budget and a production limit. | Advisor or autopilot |
| Constraint checker | A fast feasibility check of a candidate action set against the stated rules. This is the before-action hook (5.7) offered as a tool the model can also call. | "Is this plan feasible?" | Advisor |
| Supplier risk view | A score or flag from visible reliability history. | "Supplier B was late on 2 of its last 3 orders." | Advisor |
| Netting and requirement calculation (MRP style) | Gross demand, usable stock, reservations and inbound, giving net requirement and need date. This is S02.1 in the scenario map. | Net requirement for the component. | Calculator, needed for S02 |
| Exception triage | Rank open exceptions by cost at risk. | Which open order to protect first. | Advisor |

### 8.2 Three levels of help, and why the level matters

How much the tool does decides what the score means.

- **Level 0, calculator.** The tool does arithmetic the model asked for. The model still decides what to compute and what to do with it. Least distortion.
- **Level 1, advisor.** The tool proposes options (a solver's best plan, a forecast, a what-if outcome). The model reads them, can disagree, and acts. Distortion depends on how often the model just copies the advice.
- **Level 2, autopilot.** The solver decides and the harness acts. The model adds nothing. This is not an agent result. It is a reference line ("what does optimization alone achieve on this fixture?"), the same role the static `OfflineVisibleAgent` optimizer plays in the repo today.

Switch: `domain_tools` = off, calculators, calculators plus advisors. Autopilot is never an agent arm. It is run as a reference policy and reported as one, with a label that it is not a model.

### 8.3 The three-way comparison that makes this useful

Run each fixture three ways:

1. model alone (Pi bare, the bare loop),
2. model plus calculators and advisors,
3. the solver alone as a reference policy.

Then the questions are answerable. If the solver alone beats the model plus advisors, the fixture is solved by optimization and says little about the model. If the model plus advisor beats the solver alone, the model is adding something (handling ambiguity, a surprise alert, a rule the solver model did not capture). If the model alone is close to the solver, the tools are not needed for that fixture. This also helps the benchmark direction in `vision.md`: "distinguish model capability from the capabilities supplied by a solver or harness."

### 8.4 Where a solver helps and where it does not

A solver is strong when the data is known and the rules are crisp. S01 has hidden future events and partial visibility: a supplier can slip, an alert can arrive, a cancellation can come. The solver can only optimize over what is visible, with assumptions about what is not. So:

- The solver's inputs are exactly the agent-visible inputs, built by the same view code that builds the model's prompt. A test fails if the solver input contains any field not in the visible view.
- The solver must not use the hidden scenario parameters to "know" a delay is coming. If an advisor solver is given an assumed delay, the assumption is stated and comes from visible data (an alert, a history), not from the fixture.
- The interesting model work in S01 is the part the solver cannot do alone: deciding whether to trust a warning, whether to pay a premium early, how to act when the visible information is incomplete. That is where the model should be measured.

### 8.5 What-if simulation on a copy of the state

The world has a `snapshot`. A what-if tool needs a copy of the visible state that the harness can step forward without affecting the real episode and without revealing the future. Two rules:

- The copy is built from the visible view, not from the world object. If it were a deep copy of the real world, stepping it forward would reveal the real future events.
- Forward steps inside a what-if use stated assumptions (no new events unless the visible alert says so). The tool returns the assumptions with the answer.

This is a distinct engineering piece. It is also the natural base for surrogate worlds (section 10).

### 8.6 Dependencies and offline use

OR-Tools, HiGHS, PuLP, numpy and a forecasting library are new dependencies. Kish has agreed in principle to OR-Tools and HiGHS (2026-11-30), but each dependency PR is still a sensitive area in `docs/merge-risk.md` and goes to Kish. Heavy ones (PyTorch for a forecaster) go in separate optional extras so the default CI install stays light; tests use a stub forecaster. They must work offline (the project is offline by default). A solver that needs a license or a network call is out. Pin versions, and add the solver as an optional extra, as the test and trace extras are today.

### 8.7 Order of supply chain additions

Cheapest and least distorting first: calendar and lead-time calculator, cost and penalty calculator, inventory policy calculators, constraint checker. Then what-if on visible state. Then a small solver as an advisor, and a solver as a reference policy. Forecasting and supplier risk views come when a scenario has history to learn from (S01 has little). MRP-style netting arrives with S02.

### 8.8 Forecasting tool: which model

Kish asked for one forecasting tool (he named Timestral, TimeGPT and NeuralForecast) and for research on what can be used. Findings below come from web pages read on 2026-11-30. Almost all accuracy numbers are the model makers' own, or taken from public leaderboards (GIFT-Eval, TIME, fev-bench), and the pages disagree in places. Treat the table as a shortlist, not a verdict. The licence text of the chosen model must be read before use.

| Model | Maker | Size | Licence (as reported) | Runs offline on CPU? | Notes |
|---|---|---|---|---|---|
| Chronos-2 | Amazon | 120M (28M also) | Apache 2.0 | Yes. No key. Weights downloaded once. | Most used in this set. Handles several series and extra inputs (covariates). Small and fast on CPU. |
| Timestral | Mistral | 5M, 28M, 123M, 209M | Weights: "Modified MIT" with a revenue clause (no rights above USD 20M consolidated monthly revenue without a Mistral licence; covers fine-tuned derivatives). Code: Apache 2.0. | Yes, CPU. Weights downloaded once, then offline. | Released 2026-10-15. Top of the leaderboards by a very small margin, self-reported. Technical report status unclear. One independent backtest (stock prices) barely beat a naive baseline. |
| TiRex-2 | NXAI | 82.5M | Apache 2.0 (open release) | Yes | Streaming and fine-tuning are in a paid version. |
| Toto 2.0 | Datadog | 4M to 2.5B | Apache 2.0 | Small sizes yes | Trained on monitoring and synthetic data, strongest on Datadog's own benchmark. |
| t0-gamma | The Forecasting Company | about 256M | Apache 2.0 | Yes | New (2026-10-13). |
| TimesFM 3.0 | Google | about 330M | Weights: non-commercial licence. Code Apache 2.0. | GPU examples; MLX on Apple silicon | Commercial use goes through Google Cloud. Not suitable for a dataset we may later train on or sell. |
| Moirai 2.0 | Salesforce | 11.4M | CC BY-NC 4.0, research only | Unclear | Not usable for commercial work. |
| TimeGPT | Nixtla | not public | Hosted service | No. Needs network and an API key. | Paid plans after a trial (the pricing and free-credit pages disagree). No accuracy figures given. Breaks the offline default and the "no other paid model calls" rule in `CLAUDE.md` unless Kish approves. |
| NeuralForecast | Nixtla | library | Open source (my understanding, not checked in this research) | Yes | Not covered by the pages I read. As I understand it, it trains neural models (N-HiTS, TFT and others) on your own history rather than forecasting zero-shot. S01 has almost no history, so it fits S02 to S04 better. |

**Decision (Kish, 2026-11-30): offer both Chronos-2 and Timestral**, as two interchangeable forecaster back ends behind one tool, chosen by a switch (`forecaster` = none, chronos2, timestral, baselines only). Same inputs, same output shape (median plus quantiles), so they can be compared head to head against each other and against the plain baselines. Reading the Timestral LICENSE stays a precondition before its weights are used.

**Classical forecasters (Kish, 2026-11-30): also offer moving average, STL and ETS** as additional back ends behind the same tool. Moving average is plain arithmetic with no dependency. ETS (exponential smoothing) and STL (trend and seasonal split, then a simple forecast) come from `statsmodels` or Nixtla's `statsforecast`, both open source and CPU only (my understanding, to be checked when the dependency PR is written). They are light, offline and explainable, so they are the honest comparison for the two foundation models and the default when history is short. STL needs enough history to see a season, so on a 5 to 10 day series it will refuse or fall back, and the tool must say so rather than return a number. The switch becomes `forecaster` = none, moving_average, ets, stl, chronos2, timestral, with the same input and output shape (median plus a range) for all.

**Original recommendation (before the decision).**

1. First choice **Chronos-2** (Apache 2.0, runs on CPU, no key, extra inputs supported). Second choice **Timestral** small or medium for comparison, only after its LICENSE is read: the revenue clause reaches fine-tuned derivatives, and nothing I read says whether its outputs may be used in training data for other models.
2. Skip TimesFM and Moirai for anything that may become shared or training data (non-commercial weights).
3. Do not use TimeGPT in the benchmark. It needs the network and a paid key, and the project is offline by default.
4. NeuralForecast later, when a scenario has real demand history.

**Honest limits of forecasting here.**

- A forecast helps with demand and lead-time estimates from visible history. It cannot predict a supplier delay or a cancellation that the visible data does not show. S01's hard parts are exactly those hidden events, and S01 has only 5 to 10 days of history. Do not expect a forecaster to move S01 scores much. S02 to S04 (demand history, calendars) are where it earns its place.
- Always compare the foundation model against plain baselines: last value, moving average, seasonal naive, simple exponential smoothing. If the big model does not beat them on our synthetic series, drop it. The baselines also make good level 0 calculators (8.2).
- Synthetic worlds make this easy to fool: the series we generate may be too regular or too random to say anything about real forecast skill. Label every forecast result PROVISIONAL.
- Use it as an advisor (level 1), never as an autopilot. The tool returns a median and a range (quantiles), and the model decides.
- Input rule (same as 8.4): only the visible history goes in. The forecast tool never sees hidden scenario parameters or future events.
- Practicalities: pin the model version and the weights hash, download once into an offline cache, load with network off in tests, and keep the default CI on a stub forecaster so CI stays light. A PyTorch dependency is a sensitive-area PR and goes to Kish.
- Newest-model caveat: most of these models are weeks to months old and the benchmark gaps between the top ones are tiny (third decimal). Choice of model matters less than whether forecasting helps at all on our scenarios.

## 9. How we measure (arms, switches, reporting)

### 9.1 The switch list

A switch is now a choice of extension, skill, tool list, prompt or setting for a stock Pi run (5.21 point 4). The configuration hash covers all of them, their versions, and the pinned Pi version.

| Switch | Settings |
|---|---|
| `loop_mode` | single_json (v0.7), multi_json, code |
| `tool_set` | v0.7, v0.8 |
| `output_shaping` | v0.7, trimmed |
| `context_package` | v0.7 prompt, v0.8 package |
| `state_record` | off, on |
| `manager` | off, on |
| `plan` | off, start only, start plus weekly |
| `skills` | off, on |
| `hooks_before` and `repair_retries` | off; on with 0, 1 or 2 retries |
| `hooks_after`, `hooks_day_end`, `hooks_error` | off, on each |
| `history` | full, last N, summary |
| `notes` | off, on (this episode only) |
| `reflection` | off, on |
| `subagents` | off, on |
| `advisor` | off, on request, on request or when stuck |
| `workspace` | off, on |
| `domain_tools` | off, calculators, calculators plus advisors |
| `forecaster` | none, moving_average, ets, stl, chronos2, timestral |
| `limits` | values fixed in the plan |
| `harness_config` | v0.7 default, or a named champion from the optimization loop (9.6), hashed |
| infrastructure (checkpoint, tracing, permissions, error table) | on or off, and must not change what the model sees (tested) |

All names are working labels.

### 9.2 Arms

An arm is one setting of the switches, run on the same fixtures with the same models. The method:

1. **Baseline arm:** all switches off. Must equal v0.7 (rule 2 in section 4).
2. **One-at-a-time arms:** baseline plus one switch on. This is how we see what each part does alone.
3. **Pair arms:** only for combinations that make sense together (state record plus manager; hooks plus repair; calculators plus code mode).
4. **Full arm:** everything on that is meant to ship together. Reported last, and always next to the baseline.

The number of arms multiplies the cost. Each arm of the eval19-5 shape is 60 episodes (6 models by 5 fixtures by 2 repeats) and the Sarvam share of that is a small amount of INR on actual usage (eval19-3 spent about INR 86; the v0.7 rerun is estimated at about INR 100, both PROVISIONAL). Manager, sub-agent, reflection and code mode change the number of calls per episode, so estimate each arm from a mocked dry run before pricing it, and put the worst-case in the plan before any call.

### 9.3 Statistical honesty

Two repeats per fixture, five fixtures, is 10 episodes per model per arm. That is enough to catch a large effect or a breakage. It is not enough to claim a small improvement, because models are not deterministic and the fixtures are few. Report counts with the raw episodes, call a result "unchanged" when it is within noise, and do not rank arms on small differences. If an arm change looks important, add repeats on that arm only, and say so in the plan.

### 9.4 What gets reported for every arm

- The switch settings and a hash of the harness configuration.
- The checker's results: on-time orders, penalties, cancelled value, unit days late, net cost, feasibility, replay reproduced, leak-free. Separately.
- Harness numbers: model calls per episode, tokens, blocked attempts, retries, repairs, hook decisions, sub-agent calls, solver calls, time, cost in USD and in INR.
- Which decisions the manager or a solver made, so "model plus harness" is stated, not hidden.
- Episodes lost to harness failures, counted separately from episodes the model failed.

### 9.5 The checker

Settled by Kish on 2026-11-30: the reference world is S01 v0.7 and the reference checker is `dynamic_verifier_v7`. On 2026-12-29 the loop around them became stock Pi (5.21), so the baseline arm is Pi bare, and the v0.7 loop runs beside it as a bridge arm. The checker and world are unchanged.

### 9.6 Automatic harness improvement (the Meta-Harness loop)

Kish asked (2026-12-08) to fold in a Meta-Harness style optimization loop. This section designs it. It is design only. Nothing here is built, run or priced.

**What the paper says.** "Meta-Harness" (Lee, Nair, Zhang, Lee, Khattab, Finn, arXiv 2603.28052, 2026) is an outer loop that improves a harness automatically. A coding agent (the "proposer", Claude Code with Opus 4.6 in all their experiments) reads a growing folder that holds every earlier candidate's source code, scores and execution traces, and writes a new candidate harness. Each candidate is run on a search set, and the loop keeps a frontier of candidates by score and context cost. Reported results (the authors' numbers, which I read through a page summary, not the full text; the last few thousand characters were cut off and I could not check the appendices): on online text classification the best harness beat a strong hand-built baseline by 7.7 points with about a quarter of the context, and on a terminal-tasks benchmark it ranked near the top for two models. In their ablation, giving the proposer full traces did far better than giving it scores only or scores plus a summary (median search accuracy about 50 against about 35). The paper reports no significance tests or variance across seeds in the text I read, and it admits that on one benchmark the search tasks and the final tasks were the same, so those gains are less clean than the held-out ones. I have not reproduced any of it, and none of it says the loop will work on supply chain tasks.

**The loop for us.** Kish's five steps, with guards for the paper's weak points:

1. **Run and evaluate** the current champion harness (at first, Pi bare) on the search set. The checker `dynamic_verifier_v7` scores it, never the proposer and never the harness.
2. **Collect artifacts** for the proposer: the checker's results, the run files, and agent traces, after the leak scan. The proposer sees search-set material only.
3. **Propose.** A separate proposer model reads the artifacts and proposes changes to the harness: prompts, tool definitions, hook settings, skills text, switch settings, and harness code. It works on a scratch copy and returns a candidate as a diff.
4. **Apply and test** the candidate on the search set over several trials, so one lucky run does not decide anything.
5. **Promote only if the improvement is statistically significant** on a separate promotion set the proposer never saw (below). Then repeat from step 1 with the promoted champion.

**What the proposer may and may not change.**

- It may edit only files on an allowed list: `harness_*` modules, prompt and skill text, tool descriptions, switch settings. Writes outside the list are refused and counted.
- It may never touch the world, the fixtures, the scenario map, the checker (`dynamic_verifier_v7` and the AST independence test), the adapters and their money guards, the tests, or any plan file. A candidate that changes any of those is rejected without being run.
- A candidate must still pass: the Pi bare configuration hash is unchanged, the no-leak tests, the verifier independence test, and replay. A candidate that fails any of these is not scored.
- Blocked attempts and harness failures stay counted separately from checker results, as in 9.4. A candidate that scores better by ending episodes early, hiding invalid actions or dropping hard cases shows up in those counts and is rejected on them.
- No candidate is merged automatically. Promotion inside the loop only means "this is the champion for the next round". Putting a candidate into `main` is an ordinary PR with a merge risk rating, and Kish reviews the diff.

**Held-out sets, so the loop does not overfit the S01 cases it tunes on.** Five S01 fixtures are too few to split and too few to trust. The plan is three separate pools:

| Pool | Used for | Who sees it |
|---|---|---|
| Search set | Proposer feedback (scores, traces) | Proposer and loop |
| Promotion set | The significance test that decides promotion | Loop only. The proposer is told "promoted" or "not promoted", nothing else. |
| Sealed final set | One report at the end of the loop, for the final champion only | Nobody until the loop ends. Each look is logged. |

- The pools are made from new fixtures generated from the S01 world with a recorded seed, in different families (different supplier mixes, delay patterns, demand levels, order books), added beside the old ones. The existing five eval19 fixtures stay untouched as the reference set and are not used for tuning.
- Held-out kinds, in order of how much they tell us: new fixtures of the same scenario; the surrogate practice worlds from section 10 (cheap, different decisions); a different model than the one tuned on (the paper did this too); and later S02 to S04, which is the real out-of-scenario test and does not exist yet. Until S02 to S04 exist, a gain that only shows on S01 fixtures is reported as exactly that.
- The proposer still learns something from "promoted or not" each round, one bit at a time. Cap the number of rounds so that leak stays small, and report the number of rounds with every result.
- Audit each candidate diff for fixture ids, fixture-specific numbers and supplier names, as the paper did with regex checks. Any hit rejects the candidate. Keep a no-leak test for the proposer's view, as for every new view.
- Sealed or private evaluation data stays out of anything a model can see (CLAUDE.md). The proposer is a model, so this applies to it in full.

**Promotion rule (all numbers PROVISIONAL, set in the plan before any call).**

- Compare the candidate against the current champion on the promotion set, same fixtures, same models, same seeds, paired by fixture and trial.
- One primary metric, named in the plan beforehand (for example on-time orders, or net cost, not a blend). Other checker metrics are guard rails: no worse than the champion beyond a stated tolerance, and no rise in invalid actions, leaks, replay failures or episodes lost to harness errors.
- Trials: enough repeats that the test has power. Two repeats on five fixtures, as in eval19-5, cannot show a small gain (9.3). The plan states the number of fixtures and repeats and how that was chosen.
- Test: a paired permutation or bootstrap test on per-episode differences, one-sided, with a correction for the number of candidates tried so far (many candidates tested against the same set will produce a winner by luck). Also measure the noise first by running the champion against itself on the promotion set, and require the candidate's gain to exceed that noise.
- If the test is not clearly met, the candidate is not promoted. "Not enough evidence" is a normal result.
- Results are reported as "model plus these switches plus this tuned configuration", with the tuned configuration hashed. A harness tuned on one model is also reported on the held-out models, and a drop there is shown, not hidden.

**Cost caps per round.** The proposer is the new cost. The paper's own estimate is about 10 million tokens of context per iteration for the proposer, and it used a frontier coding agent. Our rules limit what we can use: OpenRouter free models only at a USD 0 ceiling, Sarvam only through its adapter with a hard cap of INR 10000 per run, and no other paid model calls. So a Claude-class proposer through an API is not allowed under today's rules. Options for the proposer, for Kish to choose in the plan: a free OpenRouter model, a Sarvam model, or a Claude Code session started by Kish for each round (the cost is Kish's own plan, not an API call, and each candidate then arrives as a PR, which fits the one-PR-per-issue rule). Caps, all PROVISIONAL and inside the INR 10000 run cap:

| Cap | Proposed starting value | What happens when hit |
|---|---|---|
| One candidate evaluation (all trials, search set) | INR 300 | The evaluation stops and the candidate is marked "not scored". |
| One round (proposer plus all evaluations plus promotion test) | INR 1000 | The round stops, the champion stays, the loop logs why. |
| The whole loop | INR 3000 | The loop stops. The sealed final set runs only if its own share of the cap remains. |
| Rounds | 5 | Stop. |
| Proposer context per round | stated in the plan | The proposer's reads are cut off at the limit. |

- Reserve before send, as `sarvam_adapter` already does. The cap includes the proposer's calls, the evaluation calls and the sealed-set run. Estimate each round from a mocked dry run first and put the worst case in the plan before any call.
- OpenRouter spend stays USD 0. USD and INR are never added together.
- A rate-limited free model makes a round slow, not expensive. Set a time cap too, so a stalled round does not hold the loop.
- Stop early after two rounds in a row with no promotion.

**Order of work.** The loop needs things that do not exist yet, so it comes late: the switch method and arm comparisons (stages 1 to 4 and 11), per-run traces in a form a proposer can read, a pool of generated fixtures, and the promotion statistics. Suggested sub-steps: (a) trace folder and proposer view with its no-leak test; (b) fixture pools and the promotion test, run with a mocked proposer and synthetic noise; (c) the whole loop with a mocked proposer and mocked models, end to end; (d) one live, pre-registered, capped run. Only (d) spends money, and it goes to Kish.

**Tests for the loop.**

- Property: the promotion test promotes a candidate identical to the champion no more often than its stated false positive rate (simulate with synthetic noise, fixed seed). It always rejects a candidate that fails a guard rail. Caps are never exceeded under any sequence of costs. The proposer's view never contains promotion-set or sealed-set data. Replay of a recorded loop (with recorded proposer outputs) reproduces the same promotions.
- Fuzz: candidates that write outside the allowed list, edit the checker or tests, include fixture ids, are malformed diffs, or crash on load are rejected cleanly with state unchanged. Proposer outputs that are huge, empty, or try to read held-out paths.
- End to end: a whole mocked loop through the real runner, checker and replay, including a rejected candidate, a promoted one, a cap stop and a resume after a kill.
- Browser: if the loop gets a report page, a Playwright test that what a person sees (rounds, candidates, p-values, spend against caps) matches the loop's record.

## 10. Surrogate practice worlds and training data

The paper's most practical idea, as summarized, is surrogate harness training: simple synthetic environments with simulated tool calls, used to train one decision at a time, instead of running the full agent every time.

For us, a surrogate world is a tiny scenario for one S01 decision, with its own small checker:

| Surrogate | The one decision | Its checker asks |
|---|---|---|
| Recovery purchase | Given one alert and three offers, buy, how much, or wait. | Was the purchase feasible, within budget, and not worse than a stated reference? |
| Production release | Given stock, inbound and demand, how many units to release. | Was it above zero and within limits? Did it avoid stock-outs without waste? |
| Warning trust | Given a warning that may or may not become a delay, act early or hold. | Cost under both outcomes. |
| Rule reading | Given a rule and a proposed action, is it allowed, and why. | Right answer and right rule id. |

Why they are useful: cheap to run, many variants, and each decision can be tested alone, so we can see which small skill a model lacks. They are also the realistic route to training examples, since a good decision on a small world is easier to verify than a whole episode.

Rules:

- A surrogate is generated from the agent-visible form of a decision, never from hidden parameters. No sealed or answer-key data goes in.
- Each surrogate has its own checker, independent of the code that generates it, in the same spirit as the main verifier.
- Surrogates are a separate track from the benchmark. A model trained or tuned on surrogates is not evaluated on the same surrogates. Keep a held-out set, and keep sealed evaluation data separate as `CLAUDE.md` requires.
- Training use needs the admission rules in `docs/admission.md` and a check of each provider's terms (Sarvam, Nemotron, Ernie, Gemma), which is already an open item in project memory.
- Nothing here claims training value. A surrogate that is internally consistent is not automatically representative of real supply chain work, and practitioner review is still owner review only.

Surrogates are not needed to build the harness. They are listed here because the harness's decision list (5.3) is the same list the surrogates come from. Build the decision list once, and both use it.

## 11. Testing plan

This follows the testing rule in `CLAUDE.md`: property tests first, then fuzz, then end to end, then browser tests when a page changes. A criterion with no test is reported as a gap, never as passing. Each stage in section 12 also gets a traceability entry.

### Property tests (Hypothesis, fixed seed in CI)

- With every switch off, the harness's configuration hash equals the pinned Pi bare hash, and the recorded run for generated action sequences equals the pinned Pi bare run. A separate statistical test compares Pi bare with the v0.7 loop (5.21).
- State record equals the world's complete view after every step.
- Every harness-built prompt contains only fields from the agent-visible view (no leak), for generated worlds.
- No action executes more than once, including across retries, repairs, checkpoint resume and code mode.
- Conservation, no negative stock, and budget never exceeded, with the harness in the loop, exactly as without it.
- A resumed run (from any day checkpoint) equals an uninterrupted run, for a stub model.
- Code mode: a program's world effect equals the same calls made one at a time.
- Calculators and solver advisors: outputs agree with a simple independent reference calculation; a solver's plan is feasible under the stated rules; solver input contains only visible fields.
- The verifier accepts every valid harness run and rejects every tampered one, and still does not import simulator or harness code (the AST test stays).

### Fuzz tests

- Malformed, duplicated, out-of-order and extreme tool calls through every loop mode: rejected cleanly, state unchanged, no crash.
- Hostile model output: huge replies, invalid JSON, injected instructions in tool results, notes or skills that try to redirect the harness.
- Code mode escape attempts, infinite loops, memory blow-up, calls to tools not granted.
- Workspace escape attempts (path traversal, reading fixtures, reading the checker, network).
- Damaged checkpoints and damaged transcripts: refused, not trusted.

### End to end

- A whole S01 episode through the real runner, harness, checker and replay, with a mocked model transport at the network edge only, for the baseline arm, for each one-at-a-time arm, and for the full arm.
- A kill-and-resume episode.
- A no-leak scan over everything the model saw, per arm, including notes, skills, summaries, sub-agent messages, workspace files, solver inputs and traces.

### Browser tests

Only when a page changes. If the report, timeline or evidence pages gain harness fields (switch settings, blocked attempts, hook decisions), add Playwright tests that load the page and check that what a person sees matches the data, with real screenshots. If a stage adds no page, say so in its traceability entry.

### What tests cannot show

Software tests show the harness works as designed. They do not show it helps a model, generalizes, or has training value. Only the pre-registered arm runs speak to the first, and nothing here speaks to the other two.

## 12. Suggested build order

Update 2026-12-29: the stages below were written for our own loop. With stock Pi as the base, stage 1 is the Pi skeleton and bridge described in its row, and stages 5, 6 and 8 mostly configure and test what Pi provides. The order stays.

Each stage is its own issue and its own PR to `main`, with a merge risk rating per `docs/merge-risk.md`, green CI, and a diff review. Commit and push after each stage. Nothing starts until Kish says go. The expected rating is a guess and gets redone on the real diff.

| Stage | What | Why now | Test gate | Expected merge risk |
|---|---|---|---|---|
| 0 | v0.7 six-model rerun on the bare loop (running in another thread) | It is the baseline. Do not touch. | n/a | n/a |
| 1 | Stock Pi skeleton: pinned Pi version and lockfile, runner that drives `pi --mode rpc`, the Python world as an MCP server, the model shim over our adapters, an idempotency key on every action, a container with no secrets. Pi bare config hash recorded in each run. Pin and describe v0.7 for the bridge arm. | Without a pinned baseline and a closed money path no comparison is fair. | Kill-and-resume (kill Pi at random points) leaves each action applied once; every model call passes the shim; no hidden data reachable from the container (escape tests); Pi bare config hash stable. | Medium to high (new runtime, CI and dependencies are sensitive areas, goes to Kish). |
| 2 | Context package builder, state record, no-leak tests for every harness view. | Everything else reads from it. Makes leaks testable in one place. | State equals view; no-leak. | Medium (agent-visible view is a sensitive area). |
| 3 | Domain state schema, calendar and lead-time, cost and penalty and inventory calculators (level 0). Constraint checker as a before-action hook, with blocked attempts counted. | Cheapest, least distorting, and useful on short tasks like S01. | Calculators match reference; blocked attempts counted; no hidden fields. | Medium. |
| 4 | Manager and decision list. Plan. Skills. First arms to run: baseline, plus state record, plus manager, plus hooks, plus skills, plus calculators. | The paper's core idea, tested against the bare loop. | Mocked end to end per arm; plan file hashed before any call. | Medium to high (model-call adapters and spending are sensitive; a plan with live calls goes to Kish). |
| 5 | Memory, compaction (stock Pi's own, configured) and reflection switches. Mechanism only. Advisor mode (5.20, spends money, goes to Kish). | Needed for long scenarios, little expected effect on S01. | Property tests on summaries; no-leak. | Low to medium. |
| 6 | Day-level checks on top of stock Pi's session resume and the world's idempotency keys, per-episode limits, error table. | Runs take hours, so resume matters. | Kill-and-resume property at every step. | Medium (run records and replay are sensitive). |
| 7 | What-if on a copy of the visible state. Solver (OR-Tools, HiGHS) as a reference policy, then as an advisor. Forecast advisor (Chronos-2 and Timestral behind one tool) with plain baselines, mostly for S02 to S04. | Answers the three-way question in 8.3. | Solver input is visible-only; feasibility property. | Medium to high (dependency change goes to Kish). |
| 8 | Code mode (stock Pi's built-in `codemode`: choose the tool list, escape and equivalence tests) and `multi_json`. | Biggest change in how the model works, biggest new risk. | Escape fuzz; equivalence property; replay. | High until sandbox tests exist (goes to Kish). |
| 9 | Workspace tools in a Harbor sandbox, sub-agents, and the existing-harness comparison arms (5.22). | Needs the sandbox from stage 8. | Escape fuzz; no-leak. | High (goes to Kish). |
| 10 | Surrogate worlds from the decision list, each with its own checker. | Cheap practice and training track. Separate from the benchmark. | Independence of checkers; held-out split. | Medium. |
| 11 | Comparison runs: Pi bare versus chosen arms (and the v0.7 bridge arm), same models, same checker, pre-registered. | The actual result. | Pre-registered plan committed first. | High until Kish agrees (spending). |
| 12 | Meta-Harness optimization loop (9.6): trace folder and proposer view, fixture pools, promotion test, mocked loop, then one live capped run. | Automatic tuning only makes sense once arms and held-out sets exist. | Promotion false-positive property; no-leak proposer view; cap property; write-outside-allowed-list fuzz. | High until Kish agrees (spending, a model editing agent-visible code). |

Stages 1 to 3 are the cheapest, give the most reliable base, and carry the least measurement risk. Stage 4 is the first real test of the paper's idea. Stages 8 and 9 are last because they carry the most leak risk.

A further point on S01 versus longer scenarios. If S01 shows no gain from the manager, that does not refute the paper's idea. The paper's reported gains are for long tasks. Design S02 to S04 so they have a longer horizon and repeated decisions, and rerun the same arms there. That is where the compositional claim can really be tested. S02 and S04 still need Kish's input (approval limits, delivery calendars, inspection and rejection, routing depth, yield, setup), as noted in project memory.

### Issue map (set up 2026-11-30)

GitHub epic #70 holds the harness issues. Four epics now sit side by side: S01 hardening #91 (what the world is), Harbor #90 (where runs happen), this harness #70 (how the agent works) and Evaluation #92 (what we learn). The old epic #1 was closed out as "S01 built". After an audit, some stages were split so each issue is one PR.

| Stage | Issues |
|---|---|
| 1 | #57, #101 (world as MCP server), #102 (model shim), #103 (connect Pi's built-in MCP to our world) |
| 2 | #58, #75 (tool set and output shaping) |
| 3 | #59, #76 (after, day-end and error hooks, permissions, tracing fields) |
| 4 | #60 |
| 5 | #61, #71 (advisor mode) |
| 6 | #62 |
| 7 | #63 (what-if), #72 (solvers), #73 (forecasting) |
| 8 | #64 (needs the sandbox #83 in the Harbor epic) |
| 9 | #65 (workspace tools and sub-agents, isolation), #74 (existing-harness arms: DeepSeek Harness, later Pi Durable); both need #83 |
| 10 | #66 |
| 11 | #67 (the first arm comparison runs right after stage 4) |
| 12 | #100 (Meta-Harness optimization loop) |
| checks | #68 |
| parked | #69 (S02 to S04, until Kish starts the next scenario epic) |

Naming (decided by Kish, 2026-11-30): harness version numbers and S01 world version numbers both say "v8". Harness files and modules use `harness_*` names so they never collide with a future S01 world `v8`.

## 13. Open questions for Kish

1. ~~Which checker is the fixed reference?~~ Settled 2026-11-30: v0.7 is the baseline, so the v0.7 world and its checker (`dynamic_verifier_v7`) are the reference.
2. ~~Is a solver allowed in a benchmark arm?~~ Kish wants OR-Tools and HiGHS as tools where a task is an optimization. Plan: advisor arm plus a reference policy, always labelled, never the headline.
3. ~~Dependencies.~~ OR-Tools and HiGHS agreed in principle. Each dependency PR still goes to Kish. Forecasting: Kish chose both Chronos-2 and Timestral (8.8).
4. **Cross-episode memory.** My recommendation is none in any benchmark arm. Confirm.
5. **Sandbox timing.** Code mode and workspace tools both need the sandbox. Should the Harbor setup (already queued after eval19-3) include this sandbox, or stay separate?
6. **Scope of the first build.** My recommendation is stages 1 to 3, then a pre-registered stage 4 run. Confirm or change.
7. **Repeat count for harness arms.** Two repeats is thin for small effects. How much Sarvam budget is acceptable per arm? (INR 10000 is the current hard cap per run.)

8. **Proposer model for the optimization loop (9.6).** Our rules rule out a paid Claude-class API proposer. Choose: a free OpenRouter model, a Sarvam model, or a Claude Code session you start each round. My recommendation is the Claude Code session for the first live run, since it fits one PR per candidate and spends no API money, with the caps in 9.6 applying to the evaluation calls.
9. **Pools for the loop.** Confirm that new generated S01 fixture families (not the five eval19 fixtures) are the search, promotion and sealed pools, and that a gain seen only on S01 is reported as such until S02 to S04 exist.
10. **Existing-harness arms (5.22).** Confirm the order: stock Pi first, DeepSeek Harness second, after a short read of its repository.

11. ~~**Which Pi (5.21).**~~ Settled 2026-12-29 by Kish: stock Pi now, revisit Pi Durable later (trigger in 5.21).
12. **Baseline change (5.21).** With stock Pi as the base, the baseline arm becomes Pi bare and v0.7 becomes a bridge arm, since v0.7 cannot be reproduced exactly inside Pi. This changes your 2026-11-30 decision. Confirm.
13. **A second runtime.** Node 22.19 or newer plus an npm lockfile next to Python, pinned exact versions (Pi 1.12.0, and any third-party package only after a source review), and CI changes. These are sensitive areas, so each PR goes to you. Confirm that is acceptable.
14. **Free models and native tool calling.** Pi expects native tool calls. If some of our free models lack them, the model shim translates to and from our JSON-in-text format. Confirm that is the fallback.

## 14. Limits of this document

- It is a design, not a result. Nothing was built, run or measured for it.
- I read the paper only through the summary Kish attached. Its claims (2 to 64 times longer tasks, a 26.9 percent average improvement, about half the inference tokens) are the authors' reported results as summarized, and the summary itself notes the comparison tests training inside one harness, not the effect of a harness alone. We have not reproduced any of it.
- The Pi findings (5.21) come from reading the Pi repository at commit `d5c6ac0` (Durable's README and parts of its spec; stock Pi's docs and examples), a small local crash-and-resume test on the published Pi Durable 1.12.0 package, and one headless run of the published stock Pi package. I did not run it against a real model, on our world, in a container with network blocked, or on a Python bridge. The feature map reflects its README and spec as read, not a full code audit.
- Stock Pi (5.21) was checked from its docs and one headless run of one prompt against a local stand-in server. Third-party packages were checked from npm metadata and READMEs only; their source was not read and none was run. Maintainer counts and activity are from npm on 2026-12-29.
- The Meta-Harness paper (9.6) and the DeepSeek Harness description (5.22) come from web pages read on 2026-12-08 through a page-reading tool, not from the paper's appendices or the makers' repositories. DeepSeek Harness rests mainly on one tutorial. Treat both as unverified until read at source.
- My description of today's loop comes from reading the repository on 2026-11-30. Stage 1 verifies it.
- All numbers (windows, retry limits, caps, costs, call counts) are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent.
- Merge risk for this PR: see the PR description.
