# v0.8 agent harness: design

Status: DESIGN ONLY. No code, no model call, no spending. Written 2026-11-30 for Kish to read and decide. Everything here is a proposal until Kish agrees to a stage. All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Nothing here is a claim about model ability, generalization or training value.

Sources: the brainstorm in the project thread, a summary of the paper "Language Model Harnesses can be Compositional Generalizers" (arXiv 2611.28298) that Kish attached, and the repository as of 2026-11-30 (`vision.md`, `CLAUDE.md`, `docs/eval19-v5-plan.md`, `src/supplychainworld/agent_runner_v7.py`, `llm_adapter_v2.py`). I read the paper only through that summary, not the full text. I read the code but did not run it for this document.

## 1. The short version

A harness is the software around a model: what it sees each turn, what tools it can use, what is remembered, and what is checked. Today ours is thin. This document proposes a richer one for v0.8, built from small parts that can each be turned on or off.

Three things make this worth doing, and one thing makes it risky.

1. Supply chain work repeats a few small decisions (read the situation, compare options, buy or wait, produce or hold, move to the next day). A harness that hands the model one small decision at a time may do better than one that hands over the whole history.
2. The same small decisions can be turned into mini practice worlds with their own checker. That is cheap, and it is a plausible source of training data later.
3. Supply chain has well-known tools of its own (inventory formulas, forecasts, optimization solvers, what-if simulation). A supply-chain-specific harness should offer them.

The risk is the measurement. If the harness or a solver does the thinking, a good score measures our harness, not the model. So the rule for the whole design is:

**Every part is a switch, the world and the checker never change, and every harness setting is compared against the bare v0.7 loop on the same fixtures. A result is always reported as "model plus these switches", never as "the model".**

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

## 3. Where we start: today's loop (the v0.7 baseline)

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

1. **The world and the checker stay untouched.** New code lives beside the old (`*_v8`). Earlier versions, fixtures and evidence are never edited.
2. **Every part is a switch, off by default.** With every switch off, the v0.8 harness must reproduce the v0.7 loop exactly: same prompts, same tool calls sent, same recorded run. A test pins this. If it fails, the comparison is not fair.
3. **The harness sees only what the agent could see.** No hidden scenario parameters, no answer keys, no sealed benchmark data, no future events, in any prompt, note, summary, skill, sub-agent message, workspace file, solver input or trace. Every new view gets its own no-leak test.
4. **The checker still grades the actions that actually happened.** A hook must not hide model mistakes from the score. If a pre-check blocks a bad action before the world sees it, the blocked attempt is counted and reported as its own number, so "invalid actions" does not quietly drop to zero because the harness fixed them.
5. **Results are never blended.** As in eval19-5, report on-time orders, penalties, cancelled value, unit days late and cost separately, plus the harness numbers (calls per episode, blocked attempts, retries, tokens, cost). USD and INR are never mixed.
6. **Every arm is pre-registered.** The switch settings, the fixtures and the repeat count are written in a plan file, hashed, and committed before any model call, as eval19-5 does. A plan committed after a call is not a pre-registration.
7. **Money rules stand.** OpenRouter free only, USD 0. Sarvam only through `sarvam_adapter`, INR 10000 hard cap per run, stated in the committed plan before any call. Extra model calls from a manager or sub-agents are counted in that cap. No other paid calls, no credentials in logs or commits.
8. **Provisional means provisional.** Any harness number (calls per day, retry limit, window size) is a starting value, not a finding.

## 5. The parts of the harness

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

Rule: a resumed run must produce the same record as an uninterrupted run would have, for a deterministic model stub. That is a property test. A checkpoint holds only what the agent could see plus harness state, never hidden scenario data.

Note: eval19-5 already resumes at the episode level. This adds the day level inside an episode.

### 5.17 Permissions

What: which tools are allowed in which mode, enforced by code rather than by the prompt. The runner already takes a `granted` set (`read`, `commit`, `advance`). v0.8 extends the same idea to the new tools (workspace, solver, what-if). A model that asks for a tool it does not have gets a typed refusal and nothing changes.

### 5.18 Tracing

What: every plan, call, hook and fix is logged. Langfuse partly covers this and stays off by default (`SCW_LANGFUSE=1`). The run files remain the record of truth. New: the full context package per call, the switch settings, and hook decisions. Never send keys, hidden scenario details or sealed data. This log is also where later training data would come from, subject to the admission rules and each provider's terms.

### 5.19 Fixed seeds and replay

What: the same run gives the same world, so harness comparisons are fair. The world is already seeded. Model calls are not deterministic, so replay of a recorded run replays the recorded model outputs against a fresh world and checks the state matches. v0.8 adds the harness decisions (manager choices, hook results, code mode scripts) to the record so replay covers them too.

## 6. Code mode and programmatic tool calling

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
