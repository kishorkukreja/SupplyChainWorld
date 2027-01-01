# Next harness version: spec (one move at a time)

Status: DRAFT for Kish to approve. Nothing here is built. No model call was made to write it. Written 2027-01-01 from the code on `main` at a60f254 (PR 173, profile `full_v4_v9`), the review `docs/reviews/s01-benchmark-2-review.md`, and one no-model measurement (section 3).

Every business number is PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Nothing here claims model ability or training value.

Words: "evidence" means read in the code or measured here. "Proposal" means my design choice, open to change. "Guess" is marked.

## 0. The short version

Order (Kish, 2027-01-01 18:23): build and test this version first. Memory, compaction, breaking the goal into tasks and the other later parts go in the version after it (section 12). This version only adds the record they will read (4.13).

1. The 2026-12-31 benchmark found that the full harness did not help, mostly because the manager and plan almost never ran (the model played the whole game in its first reply) and because most cases leave no room.
2. PR 173 (`full_v4_v9`) fixes the pacing by asking the model to go one decision at a time. It only asks. The model still holds the tools that play the game.
3. This spec makes the rule unbreakable: the model is given no tool that changes the world. It can only propose one typed move per turn. Only the manager plays, after fixed checks. If the model keeps proposing bad moves, the manager ends the day with no move and records it.
4. The live log comes first, because every later claim needs it.
5. Versions are compared in stages: basic, one-step only, then helpers added group by group. The new cases that nobody on the design side has seen decide the final claim.
6. Of the cases we have, one cannot be won (`s09-alt-cheaper-10d`, proven below), one is won by doing nothing, and only two leave real room. So the case set needs work before any comparison means much.

## 1. Answers to the five code questions

**Q1. Can stock Pi keep the action tools away from the model, so it can only propose?**
Yes, with two measures already in the code. (a) Pi takes `--exclude-tools`, and `harness_hooks.excluded_tools(mode, names)` already builds that list from the permission modes (`read`, `commit`, `advance`). (b) The shim compares every model request's tool list with a pinned list (`harness_mcp.request_tool_problems`) and stops the run if a tool appears that is not pinned. The limit is that Pi's tool list is fixed when Pi starts, not per prompt. So "no action tools" must be true for the whole session, and the manager needs its own route to the world. That route exists in the Harbor design: the world runs in a root daemon (`harbor_tasks/pi-s01/world_overlay/world_daemon.py`) behind a unix socket. The spec uses two connections: a model connection with read and propose rights, and a manager connection with play rights (section 4.2).
Also in the code: `PiRpcSession.prompt` takes a `stop_when` callback that ends a prompt the moment it returns true and sends an abort. It is used today to stop at game end. The same hook can end a turn at the first proposal, so a second proposal cannot be made.

**Q2. How much of the manager is already plain code?**
All of it. `harness_manager.py` (518 lines) makes no model call. The decision list is JSON data, the due rules are a small fixed language (`all`, `any`, facts, path comparisons), the order is fixed, and every prompt is leak-scanned. What is not code-enforced: a decision's tool list is "a request, not a lock" (off-decision calls are counted, not blocked, stated in the module header); the loop only advances if the model replies "done" (row 77 of the benchmark: six asks, prose answers, stalled); and the plan is free model prose fed back into later prompts.

**Q3. Does any outside text reach the model in scenario 1 today?**
No outside text. The only free text the model sees is (a) the world's own fixed signal and notice wording (for example "Possible delay on the primary PO (qualitative level, not a commitment)", a template with a level), (b) the world's refusal texts, and (c) text the model wrote itself (its plan, fed back). The pre-check reasons are built to avoid echoing the caller's input (`_n` in `harness_precheck.py` caps what a reason can repeat). So prompt injection is not a live risk in scenario 1. It becomes one in scenario 2 (supplier messages, purchase-order text). The cheap step now is to fix the habit: the model's own free text never goes to a tool, the advisor, or the world (already true for the advisor: `ask_advisor` takes no argument), and the `reason` field in a proposal goes to the log only.

**Q4. Can the what-if tool test moves without revealing anything the model should not know yet?**
Yes, by construction and by test. `harness_whatif.py` is pure, takes only the visible view, and says it assumes every announced arrival day holds, so an unannounced delay is not in it. `tests/test_harness_whatif.py` has a property test that the projection equals the real world when promises hold, one that the answer depends only on the visible view (`test_the_answer_depends_only_on_the_visible_view`), and one that an unannounced delay is not in the projection. One caution that is not a leak: it is still a computation of the outcome of a move, so what the model gains from it is the harness doing the sums (section 2, point C).

**Q5. Can every other case be won, and does each leave room to improve?**
Measured with no model, by playing the real v0.9 world through its tool interface with a scripted policy and grading with the independent checker (`scripts/analysis_s01_case_headroom.py`, 81 runs per case; buys on day 1 and 2, steps of 2 units, greedy production). Coarse, so "best cost" is an upper bound and "best on-time-in-full" is a lower bound.

| Case | Do nothing (on-time-in-full / net cost / unit-days late) | Best on-time-in-full reached | Cheapest cost overall | What it tests |
|---|---|---|---|---|
| `s09-sudden-5d` | 0 of 1 / 18 / 12 | 1 of 1, at cost 24 | 18 (do nothing) | Pay 6 more to meet the order, or accept it is late |
| `s09-warned-delayed-10d` | 0 of 1 / 30 / 20 | 1 of 1, at cost 24 | 24 | Buy early: room on cost, lateness and on-time-in-full |
| `s09-warned-no-delay-10d` | 1 of 1 / 0 / 0 | 1 of 1, at cost 0 | 0 (do nothing) | Restraint only. The best play is no play |
| `s09-multitier-cancel-10d` | 0 of 2 / 67 / 48 | 1 of 2 in this search | 34 | Room on cost and lateness. See the note on the metric below |
| `s09-alt-cheaper-10d` | 0 of 1 / 78 / 52 | **0 of 1** | 30 | On-time-in-full cannot be met. Cost and lateness only |

- `s09-alt-cheaper-10d` cannot be won on-time-in-full, and this is arithmetic, not only search: 12 units are due on day 3, 4 components are on hand, the alternate lot arrives on day 3, and capacity is 4 a day, so at most 4 + 4 = 8 units can be finished by day 3. That matches the benchmark (0 of 24 in both arms). It is a floor.
- `s09-warned-no-delay-10d` is won by doing nothing, so it measures over-buying, not skill.
- On `s09-sudden-5d` the scenario's own prices say doing nothing (cost 18) is cheaper than meeting the order (cost 24). Whether that is right is a practitioner question about the penalty size. As it stands, a cost score rewards not acting and an on-time-in-full score rewards acting. The two measures disagree on this case (choice 1 in section 11).
- What "on-time-in-full" meant in the benchmark (settled from the saved scorecards and the code): the primary number is `otif_orders_met`, a count of orders met on time and in full, per episode (`harness_benchmark.PRIMARY_METRIC`). It is not a rate and not "the episode was on time". The single-order cases score 0 or 1. `s09-multitier-cancel-10d` has two orders (key K1 and standard S1). In all 16 scored multitier episodes from the benchmark that I could read, the result was 1 (K1 met, S1 not) in 15 and 0 in 1; 2 more had no scorecard. A search over every buy quantity from 1 to 8 on days 1 and 2 (289 runs) found no play that meets both, so 1 is the most that case allows. So the 92 percent in the review is "the key order was met in 92 percent", and the published numbers are right as counts. What was loose is the word: a reader would take "on-time-in-full 1" to mean the whole episode was on time. This spec says "orders met" and states the maximum per case (1 of 1, 1 of 1, 1 of 1, 1 of 2, and 0 of 1 for the dead case).
- So only `s09-warned-delayed-10d` and `s09-multitier-cancel-10d` leave clear room in both cost and service, and `s09-sudden-5d` leaves room on a trade-off. The five cases are not a good test bed. Replacement and new cases: section 8.

## 2. Critique of the idea list, and of the coordinator's four changes

I agree with the direction. Where I differ or add:

**A. One-step by type check alone is not enforced.** Agree with the coordinator. A type check shows a move has a valid shape. It does not stop a second move. The lock is the tool list (Q1). Types still earn their place: the proposal is parsed into a closed set of move types, and the manager never passes raw model text to the world.

**B. "Call the adviser after two blocked moves in a row" would almost never fire.** Agree, with a correction to the evidence. The 15 of 1,319 figure counts refusals by the world only. Under the full harness, pre-checks block before the world, and the blocked counts were not saved in that run (review section 3), so the true rate of bad proposals is unknown for the full arm. It is still low: plain Pi's refusals are 15 of 1,319 across both arms, and the stuck rule was estimated at 1 to 3 percent of episodes. Use triggers that fire in normal play (section 5.7), and keep the limit of three.

**C. The harness can end up playing the game.** Agree, and this is the main design risk. Rule: the manager's only judgments are rule checks (legal or not). It never says a legal move is good or bad. It may show a projection and the model decides. But note that even a shown projection moves work from the model to the harness: the benchmark's question "does the full harness help" mixes "the model reasons better" with "the harness computes for it". That is fine if we say it. It is why the comparison is staged (section 9): the what-if preview is a separate stage from the structure.

**D. "Keep a part only if scores improve" needs too many runs.** Agree, with a sharper point. The last run's margin was about plus or minus 0.10 on on-time-in-full with 60 pairs. Halving it takes about four times the runs, for each part. The better lever is the measure, not the run count: on-time-in-full is 0 or 1 per episode, and at least three of five cases sit at its floor or ceiling. A continuous measure on cases with room has far more power per run (section 9.3). I did not compute the power from the rows; the pre-registration does that first, from the existing 120 rows, before the repeats are fixed.

**E. On Kish's own points.**
- "Manager runs the same steps in the same order every day": the current manager runs decisions only when due (deterministic, but not the same steps every day). Keep the due rules. They are plain code and reproducible. A fixed order each day is a stricter alternative that would force irrelevant questions.
- "Calculators before each decision, shown to the model" and "what-if before each big move": both are the harness doing the sums. Allowed, but labelled, and tested as their own stage. Only the what-if preview on a proposed buy is in the first helper stage (5.6). Unprompted sums are not pushed.
- "Adviser after two blocked moves": replaced by better triggers (5.7).
- "Prompt injection": not live in scenario 1 (Q3). Build the typed habit now, the real defence in scenario 2.
- "Do logs first, then timing": agree. One correction of fact: session files are now saved at the end of each container run (PR 171). That is not "as it happens". A machine failure can still lose them. Section 4.1.
- "Check the ties again once the harness works": agree, and replacing the unwinnable case is not enough by itself (Q5).

**F. Missing from the list.** The coordinator named three: a fallback, unseen cases, and a third version to compare. I add: (i) the primary measure must be settled before any run, because the two candidate measures disagree on at least one case; (ii) a per-turn, per-day and per-episode request limit, sized from data, since the old flat cap of 169 let a loop run to INR 39 (row 40); (iii) a rule that a run dominated by fallbacks is reported as such, never silently dropped or counted as a model failure.

## 3. What is being built: one picture

```
Model (Pi)  <-- read tools, calculators, propose_move -->  Relay  -->  World daemon (root)
   ^                                                                     ^
   | one prompt per turn, manager-chosen menu                            | play rights, manager only
Manager (plain code) ---- checks ---- plays ----------------------------+
   |
   +--> host live log (append-only, hash-chained, written before each play)
   +--> advisor (host shim), only on manager triggers
```

### 3.1 Which layer enforces each rule

Three layers do the enforcing, and two more stand behind them. The model cannot skip any of them, because it holds no tool that plays.

| Layer | What it is | Where it lives | Can the model skip it? |
|---|---|---|---|
| 1. No play tool | The model's tool list has no `commit_recovery`, `release_production` or `advance_day` | Pi's `--exclude-tools`, the shim's pinned tool list, and the separate manager connection to the world | No. A tool that is not offered cannot be called |
| 2. Fixed form | One move per turn, as a closed typed proposal | `propose_move` parsed by the manager; the turn ends at the first proposal (`stop_when`) | No. Anything else is a bad proposal |
| 3. Hooks and checks | The 13 pre-check rules before every play; the after, day-end and error hooks record after it | Manager code on the play path. The server-side hooks still write their records after each play | No. The play path is the only path |
| 4. World's own refusal | The world refuses rule-breaking moves whatever the checks said | The simulator | Not relevant: it is the last guard |
| 5. Independent checker | Scores the run from the world's record, never from the harness | The checker | Not part of enforcement; it is why a hidden bug still shows up |

| Rule | Layer |
|---|---|
| The model cannot change the world itself | 1 |
| Only one move per turn | 1 and 2 |
| Only known move types and sizes | 2 |
| Budget, offer window, capacity, material, open demand, one release a day | 3, then 4 behind it |
| Every block and play is recorded | 3 and the live log |
| Three bad proposals end the day with no move | Manager loop (4.4) |
| No move before a plan | Manager loop (4.6) |
| Adviser at most 3 times | Manager (4.7) |

Two honest limits. Today the hooks sit inside the world server and run on the model's own play calls; in this design the model has no play call, so the checks move to the manager's play path and the server-side hooks are kept only for their records. And a check that raises an error passes the move to the world (it fails open, counted as a check fault), so layer 4 is what holds in that case.

## 4. Parts that are IN, in full detail

### 4.1 Live log (build first)

**Behaviour.** Every event is sent to the host as it happens, not at the end of the run. Events: `turn_start`, `model_request` (count only; bodies stay in the shim's own request ledger), `tool_call`, `proposal`, `check_result`, `preview`, `play_intent`, `play_result`, `block`, `fallback`, `plan`, `replan`, `advisor`, `day_end`, `stop`. Each carries `seq`, a hash of the previous event, the day, the turn, and a small body of what the model was shown or said. Nothing hidden is in a body (bodies are built from the visible view; the existing leak scan applies).
**Transport.** The host already runs a loopback shim that the container reaches for the model and the advisor. The log uses the same route: an append endpoint on the host that writes one fsynced line per event. The container has no other way out.
**Write-ahead rule.** `play_intent` is logged before the world call and `play_result` after. The world's `action_id` makes a repeated play safe, so after a crash the manager reads the log, finds an intent with no result, and repeats that play with the same id.
**Failure.** If the host cannot write the log, the manager does not play. The episode stops as `log_unavailable`, recorded as a harness loss (not a model failure), and resumes from the last complete day.
**Limits.** A body is at most 4,000 characters. An episode log has a size cap; passing it ends the run as `log_full`.
**Tests.**
- Property: for any event sequence, the hash chain verifies; changing, dropping, reordering or truncating any event is detected.
- Property: a log always satisfies "every `play_result` has an earlier `play_intent` with the same action id".
- Fuzz: events with huge bodies, unicode, control characters, duplicate seq, out of order delivery; the host endpoint rejects cleanly and state is unchanged.
- End to end: kill the container at random points during a scripted episode (stub model); the host log holds every event up to the last played move; the resumed run reaches the same world record as an uninterrupted one.
- Browser: the report page lists the same moves, blocks and fallbacks as the log, with a real screenshot.

### 4.2 One-move rule (propose only)

**Model connection.** Tools: `read_state`, `read_recovery_offers`, `read_scorecard`, the calculators, `calc_whatif`, `ask_advisor` (only if that profile has it), and one new tool `propose_move`. `commit_recovery`, `release_production` and `advance_day` are not in the list (excluded at Pi start and pinned in the shim).
**Manager connection.** Play rights only, used only by manager code. Its route is a second socket that the model's process cannot open (root-owned, different path; the existing daemon already separates the host from the container).
**`propose_move` arguments** (a closed set, no other fields accepted):
- `move`: one of `buy`, `release`, `end_day`, `pass`.
- `choice` (for `buy`): `expedite` or `alternate`.
- `quantity` (for `buy` and `release`): a whole number from 1 to 1,000,000.
- `reason`: plain text, at most 200 characters. Logged only. It never reaches the world, the advisor, or a later prompt.
- `end_day` means one day only. The v0.9 `days` argument is not offered to the model.
**One per turn.** A turn is one prompt from the manager. The first `propose_move` result ends the turn (`stop_when`). The manager tells the model which move types are legal this turn (its menu). A proposal outside the menu is a bad proposal.
**What "type checked" means here.** The proposal is parsed once, at the boundary, into a frozen closed type. Unknown fields, wrong types, booleans used as numbers, missing or extra fields, and out-of-range numbers are bad proposals. Nothing downstream sees raw text.
**Failure.** No proposal in a turn (prose reply, cut reply, or the per-turn request cap reached) is a bad proposal.
**Tests.**
- Property: for any sequence of model behaviours (valid, malformed, repeated, none), the number of world-changing calls in a turn is at most one, and it is made by the manager.
- Property: the model connection can never reach a tool with `commit` or `advance` authority (every tool name, including near matches and case changes).
- Fuzz: proposals with oversized numbers (thousands of digits), negative, float, string, nested objects, duplicate keys, injection text in `reason`. The system rejects cleanly, leaves the world unchanged, and `reason` appears nowhere except the log.
- End to end, real Pi with a scripted hostile model stub: it calls `commit_recovery` by name, proposes twice in one turn, proposes in the wrong menu, never proposes; the world record shows none of these reached it, and the run ends correctly.
- Existing AST test that the verifier imports no simulator code stays; a new test that the model-facing server module cannot import the manager's play client.

### 4.3 Manager loop

**Behaviour.** Per day: (1) build the state record update; (2) decide by fixed rules (the existing due rules) which decisions are due; (3) for each, run turns until the decision is done or the bad-proposal limit is reached; (4) when nothing else is due, offer `end_day`; (5) the manager plays `end_day` when the model proposes it, or falls back (4.4). The decision list stays data (`decisions_s01_v2.json`), now with the move types each decision allows, replacing the tool lists.
**Limits (starting values, PROVISIONAL, set again from the small test before the plan is frozen).** Model requests per turn: 8. Bad proposals per day: 3. Model requests per day: 24. Requests per episode: set from data (the largest plain-Pi episode in the last run took 38 requests; the cap is days times 24, not a flat 169). No money limit is added (Kish's rule), the request caps only stop loops.
**Tests.**
- Property: every episode ends; the day count rises by exactly one per `end_day`; no day has more than the allowed turns.
- Property: the manager's decisions are a pure function of the state record (same record, same next decision).
- Stub-model end to end through the real runner, world daemon, independent checker and replay.
- Mutation testing (the repo has a stage-1 process) on the manager, the proposal parser and the check module, to prune weak tests.
- TLA+: see section 10. Yes, the loop is covered.

### 4.4 Fallback

**Rule.** A bad proposal is: unparsable, outside the menu, blocked by a check, no proposal, or a per-turn cap hit. After 3 bad proposals in one day, the manager plays `end_day` with no other move, and logs `fallback` with the reasons. It plays no other default move. A default production release would be the harness playing the game.
**Reporting.** Fallback days are counted per episode and shown beside every score. An episode with fallbacks on more than a quarter of its days is marked `harness_dominated`, reported separately, and never dropped or counted as a model win or loss without that mark. (The one quarter is a guess; fix it in the pre-registration.)
**Tests.** Property: no day has more than 3 bad proposals before a fallback; a fallback plays exactly `end_day`; a scripted model that is always wrong finishes the episode in the horizon number of fallbacks. Fuzz over any mix of bad proposals. End to end with an always-wrong stub.

### 4.5 Reply form and length

**Behaviour.** The reply is the tool call. Free prose is not needed. The output limit stays 16,384 tokens (PR 173). A reply that stops on length with no tool call is a bad proposal, not a lost episode (three of 120 episodes were lost this way). The `reason` field keeps a short line of thought. Pi's thinking flag stays off, as set.
**Tests.** Fuzz with cut replies (stub returns `length` with partial tool call JSON); property that a cut reply never changes the world.

### 4.6 Plan gate and replan triggers

**Behaviour.** The first turn offers only a plan (prose, at most 120 words). No move is legal before a plan is kept. The manager replans by code, when: a new signal or notice appears, an order is cancelled, a recovery lot's arrival day changes, or the recovery budget reaches zero; at most 3 replans per episode. The plan text is shown in later decision prompts (as now), scanned, and never sent to the advisor or the world.
**Tests.** Property: no move is played before a kept plan; a replan fires on exactly the listed state changes and never otherwise. End to end: the plan is written on day 1 in every episode (the benchmark had 4 of 60).

### 4.7 Adviser

**Triggers (manager decides; the model cannot ask).** (1) Once, to review the first plan. (2) When the what-if preview of a proposed buy shows any order late with a penalty. (3) After two bad proposals in a row. The limit stays 3 per game (existing `MAX_PER_EPISODE`). The adviser is `glm5.3` for all models (existing setting); a model never advises itself (the existing rule; glm5.3 advising glm5.3-flash is a different model but the same family, a point to note in the results).
**Unchanged.** `ask_advisor` takes no model text; the adviser sees the visible view without the last outcome plus the world's fixed refusal sentences; about INR 1.4 a call. Advice text is length-capped and scanned before it goes to the model. The advisor tool is not given to the model in this version; the manager calls it, so "a tool the model never calls" cannot recur.
**Tests.** Property: calls never exceed 3; each call has a logged trigger; the request body is a function of the visible view only. Fuzz: adviser reply with injection text or oversize; it is capped, scanned, and cannot change a move. End to end with the host shim stub (the ledger shows calls only when triggers fired).

### 4.8 What-if preview and calculators

**Behaviour.** For a proposed `buy`, and only a buy, the manager runs `calc_whatif` itself (two projections, one with production at max and one with none, so neither nudges), shows the totals to the model, and asks for `confirm` or one revised proposal. Then it runs the checks and plays. No value judgement is made by code. The calculators stay as model-callable tools in the helper stage; the manager does not push them.
**Tests.** Existing: projection equals the real world; depends only on the view; unannounced delay absent. New: property that a preview never changes the world or the record; that confirm or revise happens at most once per buy; that a preview is produced for every buy and for nothing else.

### 4.9 Four checks (moved into the manager)

**Behaviour.** The existing 13 pre-check rules (`harness_precheck.RULES`) run on every proposal before the play. A block returns the rule and a reason that names only visible facts, and is logged. The world's own refusal stays in force behind it, and the independent checker still marks the run. Keep the fail-open rule for a check that raises (it passes to the world and is counted), because the world is the authority, not the check.
**Tests.** Existing property tests stay. New: each rule has a hand-worked case; every block is logged with its rule; a blocked call never reaches the world; the blocked count is saved (it was not saved before).

### 4.10 Skills

**Behaviour.** Unchanged: the manager adds a skill to a decision prompt by fixed rule. Skill files carry method only, never a digit (existing test `skill_problems`), and are written without sight of the unseen cases (section 8).
**Tests.** Existing no-digit and no-fixture-number tests, plus a check that a skill file's hash is in the run's configuration hash.

### 4.11 Limits, errors and resume

One table of failures and responses (section 6). Day-level resume: each day boundary is a logged checkpoint; resume starts Pi with its session file and the manager reads the log. Test: resumed run equals uninterrupted run for a scripted stub (property, over random kill points).

### 4.12 Tracing and replay

Our run files stay the record. Langfuse export stays optional. The manager's decisions, blocks, previews and fallbacks are added to the replayed record, as the v0.8 design said.

### 4.13 Run ledger (the record later parts will read)

**Behaviour.** The manager, in code, writes `ledger.jsonl` beside the live log. The model never writes it and cannot edit it. Contents, all from agent-visible views only:
- `goal`: the structured goal as the model was told it (the order list, due days, tiers, budget, horizon as visible), plus the hash of the first prompt.
- `start_state`: the full visible view on day 1.
- one `transition` per manager turn that reaches a decision: `seq`, `day`, `turn`, the parsed move (or `none`), `state_before` (hash, and the visible changes since the last ledger line), the result (accepted or refused by the world, with the world's reason), any `block` (rule and reason), any `fallback`, `state_after` (hash and visible changes), and the plan version in force.
- `reason` text from the model is stored in a field marked `model_written` and is the only free text in the file.
**Why now.** Compaction and memory in the next version (section 12) read this file. If it is not written by code from the first run, those parts would have to read the model's own words about what happened.
**Failure.** Same as the live log: if it cannot be written, the manager does not play.
**Tests.**
- Property: replaying the ledger's moves against a fresh world reproduces every `state_after` hash (ties it to the world's replay).
- Property: the ledger rebuilt from the live log equals the ledger written during the run.
- Property: the same hash chain rules as 4.1; no event is missing between two played moves.
- Fuzz: model text with injection strings, control characters and huge sizes only ever lands in `model_written` fields, capped.
- No-leak test: no hidden scenario field, fixture name or unseen-case parameter appears in any ledger line.

### 4.14 Langfuse export (standard last step of every test run)

**Why nothing shows in Langfuse today (evidence).** The export code is built and tested with a fake client (`harness_langfuse.py`, PR 141; `docs/harness-langfuse.md` says no trace has been sent). It is a separate script, `scripts/harness_langfuse_export.py RUN_ID`, that nobody calls at the end of a run. It is off unless `SCW_LANGFUSE=1`. It reads Pi's session files, and the benchmark's containers deleted them with each container (fixed for later runs by PR 171, but no run since). So the benchmark run was never exported and could not have been afterwards.
**Behaviour.** The "Send all traces to Langfuse" thread owns the export itself: the standard last step of every test run is its `langfuse_run_export.report_after_run(run_dir, diag_dir, run_id)`, on by default (`SCW_LANGFUSE=0` switches it off; the switch module is `tracing_v3`). New plans bind run scripts by hash, so the v1 run script calls `report_after_run` itself; until then `scripts/run_traced.py SCRIPT ARGS` wraps an existing script. It sends every episode row, prints one line starting `LANGFUSE:`, saves `langfuse_export_<run>.json`, withholds and counts NVIDIA rows, and never raises or changes a verdict, score, ledger or exit code. v1 does not build a second exporter: it calls that function after grading and after the run row is written, and adds the v1 live log and ledger (4.1 and 4.13) to what it reads. The step runs as a separate process. It builds one trace per episode from the saved logs (the live log and ledger of 4.1 and 4.13, and Pi's session file), not from anything in the run's path. The step is on by default for test runs when the Langfuse variables are present, and otherwise reports "skipped" in the run summary.
**Never affects the run.** Any failure (no network, a refused key, a bad log, an exception) is caught, recorded as `langfuse_export_failed` with the error type only, and the run's exit status, rows, spend and score are unchanged. The export has no write access to the run's files. Trace ids come from the run label and step, so sending again never duplicates, and a failed export can be retried from the saved logs later.
**What may be sent (unchanged rules).** Only what the model was shown or said; never keys, hidden scenario data or sealed data; the plan text scanned and refused on a hit; secret-looking strings replaced.
**What is never sent.** Episodes on the NVIDIA route (trial terms). Any unseen validation case, at any time, including its name, its observations and its scores (they show case parameters). Any episode with no saved log is reported as missing, not guessed.
**Tests.**
- Property: for any failure of the client, the run's result, exit status and score are identical to a run with the export off.
- Property: export twice gives the same trace ids (no duplicates).
- Property: no episode of a sealed case or the NVIDIA route ever reaches the client, for any case, model or route name (including near-miss spellings).
- Fuzz: logs with secrets, injection text, huge or malformed lines; the export refuses or redacts cleanly and never raises.
- End to end: a full stub episode through the real runner with a fake Langfuse client, once with it working and once failing.
- One live check, by Kish's go, with one non-sealed episode fetched back and audited for keys and hidden fields (the 2026-11-23 audit covered the older traces).

## 5. Profiles and arms

| Name | What it is |
|---|---|
| `pi_bare_v9` | Plain Pi. Only change: same reply limit, stop rule and live log as the others. |
| `onestep_v9` (stage 1) | Propose-only, manager loop, four checks, fallback, live log. No plan gate, no skills, no calculators, no preview, no adviser. |
| `helpers_v9` (stage 2) | `onestep_v9` plus calculators, what-if preview and skills. |
| `planned_v9` (stage 3) | `helpers_v9` plus the plan gate and replan triggers. |
| `full_v5_v9` (stage 4) | `planned_v9` plus the adviser. |

New names, beside the old ones. `full_v4_v9` and the earlier profiles stay as they were.

## 6. Failure table

| Failure | Response | Recorded as |
|---|---|---|
| Unparsable or out-of-menu proposal | Bad proposal; tell the model why | `bad_proposal` |
| Blocked by a check | Bad proposal; the rule and a visible-facts reason | `block` |
| No proposal (prose, cut reply, cap) | Bad proposal | `bad_proposal: none` |
| 3 bad proposals in a day | Play `end_day`, nothing else | `fallback` |
| Model provider limit or timeout | Pi and shim retry and waits as today (5, 15, 30 minutes) | `retry` |
| Log cannot be written | Stop before playing; resume later | `log_unavailable` (harness loss) |
| Container or host crash | Resume from the last complete day; repeat an unfinished play by action id | `resume` |
| Check module raises | Pass to the world; count | `check_fault` |
| Any tool outside the pinned list offered | Stop the run before the model sees it | `guard_violation` |

## 7. Parts table: every part of the v0.8 design, its real state, and the decision

State is what I read in the code and the open issues. "Built" means merged and tested; "partly" says what is missing.

| Part (design section, issue) | Real state in the code | Next version | Reason |
|---|---|---|---|
| Plan (5.1, #60) | Built (`plan` start_only and weekly). Was written at the end of the game in 56 of 60 episodes | IN, rebuilt as a gate | 4.6 |
| State record (5.2, #58) | Built (`harness_context`), no-leak tests | IN, unchanged | Everything reads it |
| Manager, decomposition (5.3, #60) | Built, but only asks | IN, rebuilt | 4.3 |
| Tools (5.4) | v0.9 tool set built | IN, plus `propose_move`, minus the three action tools for the model | 4.2 |
| Output shaping (5.5) | Switch exists (`output_shaping`, shaped server); not used by the benchmark profiles as far as I read | OUT | No evidence it helps; one more variable |
| Skills (5.6, #60) | Built, four skill files | IN | 4.10 |
| Hooks (5.7, #59, #76) | Built: before, after, day end, error; permissions | IN, moved into the manager | 4.9 |
| Verification and repair (5.8) | Built as pre-check and one repair retry | IN, with the fallback | 4.4 |
| Memory (5.9, #61) | Not built; cross-episode memory off by decision | LATER (next version, section 12) | Four kinds, read from the ledger and the logs. Needs the freeze and case-disjoint rules in 12.3 |
| Compaction (5.10, #61) | Not built. Pi has its own | LATER (next version, section 12) | Code-built from the ledger: goal, original state, every move and state change, current state |
| Context budget (5.11) | Partly: the builder caps what it sends; no per-turn token budget | IN (small) | The per-turn limits in 4.3 |
| Sub-agents (5.12, #65) | Not built | LATER (section 12.5) | Plugs in at the manager as a child session with its own menu. Needs a scenario with separable sub-tasks, and a rule for how a child's proposal is played |
| Reflection (5.13, #61) | Not built | LATER (section 12) | Plugs in after day end, as episodic writes. Needs memory first |
| Breaking the goal into tasks (5.3) | Not built as a separate part; the decision list covers the daily steps | LATER (section 12.4) | A code-built task list from the goal, with status updated by code |
| Limits (5.14) | Partly: flat request caps per route | IN | 4.3, per turn, day and episode |
| Error recovery (5.15, #62) | Partly: retries, 429 waits, cut-reply nudge; no single table | IN | Section 6 |
| Durable runs (5.16, #62) | Episode-level resume built (runner, #150). Day-level inside an episode not built | IN | 4.11. The manager owns the day boundary now |
| Permissions (5.17) | Built (`granted`, `--exclude-tools`) | IN, it is the lock | 4.2 |
| Tracing (5.18, #141) | Built: Langfuse export and saved Pi session files (#171). Never run on a real run | IN: live log (4.1) and the end-of-run export (4.14) | Kish expects runs in Langfuse |
| Seeds and replay (5.19) | Built in the world and checker | IN, plus manager decisions in the record | 4.12 |
| Advisor (5.20, #153, #157) | Built. Never called in the benchmark | IN, manager-triggered | 4.7 |
| Stock Pi base (5.21) | Decided | IN, unchanged | Kish, 2026-12-29 |
| Other harnesses as arms (5.22) | Not built | LATER | After the harness and cases are settled |
| Code mode (6, #64) | Not built (Pi has it) | OUT for scenario 1 | A script can make many moves at once, which defeats the one-move rule. Revisit only as a separate, pre-registered arm |
| Workspace tools, bash (7, #65) | Not built; Pi built-ins off | OUT for scenario 1 | Adds ways to cheat and nothing scenario 1 needs |
| Domain schema, calendar, inventory and cost calculators (8.1) | Built (`harness_domain`) | IN (helpers stage) | 4.8 |
| Moving average forecast (8.1, 8.8) | Built (`calc_moving_average`) | IN (helpers stage) | Exists |
| Other forecasters: ETS, STL, Chronos-2, Timestral (8.8) | Not built | LATER | Needs a scenario with demand history (scenario 2 on). Read Timestral's licence first |
| What-if (8.5, #63) | Built (`calc_whatif`); the issue is still open on GitHub | IN | 4.8. Close the issue when this lands |
| Solvers (8.4) | Not built as tools | USED ONLY TO MEASURE | A solver for the model would solve the test. Use OR-Tools or HiGHS offline for best-possible scores (replaces my coarse search in section 1) |
| Constraint checker as tool (8.1) | The pre-check is built, not model-callable | OUT | The manager applies it; offering it as a tool lets the model probe the rules |
| Supplier risk view, exception triage, MRP netting (8.1) | Not built | LATER | Scenario 2 (netting is S02.1) |
| Surrogate practice worlds (#66) | Not built | LATER | After the harness works; each needs its own checker |
| Comparison runs (#67) | Partly: one benchmark done | IN | Section 9 |
| Meta-harness optimization loop (#100) | Not built | LATER | Needs the unseen set first, so it cannot tune against what it is judged on |

Check of the coordinator's list to Kish: it matches the code. One addition: day-level resume and the request limits are in this version, not only the fallback and the fixed form.

## 8. Cases, including unseen validation cases

**Dev cases (visible to the design side).** Keep the five. `s09-alt-cheaper-10d` is kept for history but not scored for on-time-in-full. Add, beside it, a winnable long-delay case (proposal: `s10-alt-cheaper-10d`, same idea with a lot that can meet the due day) with the headroom script showing the best reachable outcome before it is accepted. Acceptance for any case: the headroom script shows a best play that beats do-nothing on the primary measure, and the best play is not the trivial one.
**Unseen validation cases.** A separate thread creates them. This spec covers only their use:
- They are sealed: held outside the repository and outside every agent or model view until the freeze. The design side never sees their content. Only a hash of each is committed (so the set cannot change after a look).
- Skills, decision text, prompts and thresholds are written and frozen before the first look. The profile's configuration hash is committed first.
- Who runs them: the Harbor and benchmark thread, not the design thread. The design side receives only summary numbers per arm (primary measure, on-time-in-full, fallback days), never transcripts or case parameters.
- When: once per frozen design (a "look"). Two looks at most per design; a change after a look makes a new design and resets the count. Every look is logged with its hash.
- What counts as a pass (proposal, thresholds for Kish to set):
  1. No-harm: on the unseen set, the paired difference (stage minus basic) on the primary measure has a 95 percent interval whose bad end is no worse than the margin Kish sets.
  2. Claim of help: the interval excludes zero in the good direction, and the direction matches the dev cases.
  3. Fewer than a quarter of episodes are `harness_dominated`.
  4. Zero leaks and every episode replays.
- An unseen case that turns out unwinnable or trivial (by the headroom script, run by their thread) is replaced before any look, not after.
- A seen case never becomes unseen again. After a look, the cases are dev cases for the next design.
- No-leak test for each new view (CLAUDE.md), including that no case parameter appears in any prompt, log body or advisor request.

## 9. How the versions are compared

**9.1 Order.** Logs, propose-only, and the loop first (no model calls). Then scripted-stub end to end. Then the small live test (already approved, about INR 113, on the current `full_v4_v9`: it shows how real models behave before the design is locked). Then the staged comparison.
**9.2 Stages.** Basic against `onestep_v9` (structure alone). Then `helpers_v9` against `onestep_v9`. Then `planned_v9` against `helpers_v9`. Then `full_v5_v9` against `planned_v9`. Each stage starts only after the previous is read. Each stage is one pre-registered plan with a committed hash and a cost stated before any call.
**9.3 Scores (choice 1).** Three results are reported side by side for every run, arm and case, and none is blended into one number:
1. **Orders met on time and in full** (`otif_orders_met`, with the case's maximum beside it).
2. **Share of units on time** (on-time units over ordered units, both already in the checker's scorecard). It sees partial delivery that the order count hides, for example 8 of 12 units on time.
3. **Net cost** as the checker scores it (recovery spend plus penalties, less salvage).
A version is judged in that order: first orders met, then the share of units on time, then net cost. A later measure is read only where the earlier ones do not separate the versions. Guards beside them: unit-days late, fallback days, spend. There is no blended score yet (Kish, 2027-01-01 18:28: delivery, service level and cost all count). Cost regret against the best reachable cost (from the offline measurement) is a way to compare cost across cases, not a fourth headline.
On power: a count of 0 or 1 has little power on these cases, so the units share and cost are reported with intervals too, and the pre-registration states before any run which one decides a tie.
**9.4 Design.** Paired by model, case and repeat. Six models (sarvam-105b, glm5.3-flash, DeepSeek 1214, Gemma 4, Nemotron, Qwen4) only if their probes pass; Qwen4 and Gemma 4 were not scored last time. Repeats fixed after the power step in 2, point D.
**9.5 Cost.** I cannot price this without the small test. For scale: the last run was 120 episodes for INR 572, and the full arm cost about 1.5 to 2 times plain. One-step makes more, shorter requests, so expect more. The plan states the figure before any call and goes to Kish.

## 10. Testing and verification

Order from CLAUDE.md: property-based, fuzz, end to end, browser. Example tests for pinned cases only.
- **Property (Hypothesis, fixed seed in CI, failing examples saved):** one world change per turn; no play without a passing check; proposal parser is total and closed; fallback bound; hash chain; write-ahead; resume equals uninterrupted; adviser cap; no move before a kept plan; what-if equals the world; leak scan on every view.
- **Fuzz:** malformed proposals, cut replies, duplicated and out-of-order events, oversize numbers and text, injection text in `reason`, advisor replies, plan text, tool names.
- **End to end:** real Pi, real manager, world daemon, independent checker and replay, with scripted stub models: good, always-wrong, hostile (every tool name), silent, random. Mocked only at the network edge.
- **Browser (Playwright):** the report and timeline pages show each day's moves, blocks, previews, fallbacks and advisor calls, matching the log; real screenshots.
- **Mutation testing** on the manager, parser and check module.
- **TLA+ (agreed for the world rules and the run's resume and spend logic, issue 158). Should the manager loop be covered too? Yes, and first.** It is new code with the most failure paths and a small state space (day, turn, bad count, proposal, played), which is where TLC is strongest. The world rules already have the independent checker, replay and property tests, so TLA+ adds the least there. Properties for the loop: at most one world change per turn; a change only after a passing check; a day ends only by `end_day` or fallback; at most 3 bad proposals before a fallback; advisor calls at most 3; every run ends (bounded, with fairness).
- **Log auditor:** a separate script, written without importing the manager, checks real logs against the same rules. Its reading of the TLA+ transition table is the tie between model and code. Any property without a test or a model is reported as a gap.
- **Independence:** the checker stays independent of the simulator and of the harness. Fallback and block counts are harness metadata; scores come from the checker only.
- **Traceability:** `docs/acceptance/harness-next-traceability.md` (to write with the build) maps the acceptance items below to tests; a criterion with no test is a gap.

**Acceptance items.** H1 live log complete and tamper-evident. H2 the model cannot change the world. H3 one move per turn. H4 typed proposals only. H5 fallback after 3 bad proposals. H6 no move before a plan. H7 adviser capped and triggered by the manager. H8 preview on every buy, judgement-free. H9 checks logged per block. H10 resume equals uninterrupted. H11 no leak in any new view. H12 per-turn, day and episode limits. H13 unseen cases sealed and opened by rule. H14 all runs replay and verify. H15 the ledger is written by code, replays to the same states, and holds no hidden data. H16 the Langfuse export runs at the end of every test run, never affects the run, and never sends sealed or NVIDIA-route episodes.

## 11. Choices only Kish can make

1. **Scores.** Settled by Kish (2027-01-01 18:28): delivery, service level and cost all count. The spec reports orders met, share of units on time and net cost side by side and judges in that order, with no blended score. Still open: on `s09-sudden-5d` the scenario's own penalties make doing nothing cheaper than meeting the order, so cost and delivery disagree there. Until a practitioner confirms the penalties, orders met stays first.
2. **Fallback.** Recommend: end the day with no move after 3 bad proposals, record it. Alternative: play a default move (I advise against it; it is the harness playing).
3. **Cases.** Recommend adding a winnable replacement for `s09-alt-cheaper-10d` beside it and letting the other thread supply sealed cases. Alternative: run on the five as they are (two informative cases).
4. **TLA+ scope.** Recommend adding the manager loop and doing it first. Alternative: keep to the two agreed parts.
5. **Unseen pass rule.** Recommend two looks per frozen design, the no-harm margin and the claim rule in section 8, margin set by Kish after the power step.
6. **Spend.** Recommend approving the no-model build now, and taking each live run's cost to Kish before it starts, as now.

## 12. The next version: the parts marked later (design notes only, not part of this build)

Order settled by Kish (2027-01-01 18:23): build and test this version first; the version after it adds the parts below. Each needs the ledger of 4.13 and the live log of 4.1, which is why they are written in this version. Nothing here is approved for building.

### 12.1 Compaction (the whole history, not the last few days)

**What Kish asked for.** Not "keep the last 5 to 10 days", but a summary of everything: the goals, the original state, and every state change the model caused, especially the state machine.
**Design.** Code builds the compacted history from the ledger; the model never writes it. The package per turn: the goal; the original state; a table of every move so far, one line each (day, move, result, block); the state transitions as a compact table (what changed on each day and why: arrival, production, shipment, penalty); the open commitments and lots; and the current state in full. Full detail for any day is available from a read tool (`read_ledger(day)`), read-only, served from the ledger. Model-written day notes, if any, are stored apart and labelled as the model's words.
**Size rule.** A token budget per turn; when the table would pass it, older days fold into per-day lines, never dropped (move count, money spent, penalties incurred stay exact).
**Tests.** Property: compaction of the ledger is lossless for moves, spend and penalties (totals from the compacted view equal the totals from the ledger). Property: the compacted view at day d depends only on ledger lines up to d. Fuzz: ledger lines with extreme values and text. No-leak test. Comparison: with and without compaction on games long enough to need it (the new long cases), not on 5 to 10 day games where it cannot matter.
**Before it is built.** A scenario or case long enough to overflow the prompt; the ledger schema settled by one real benchmark run.

### 12.2 Memory: four kinds

| Kind | What it is here | Source | Write rule |
|---|---|---|---|
| Working (short term) | The per-turn package: goal, tasks, compacted history, current state, the decision's facts | The manager builds it each turn | Rebuilt every turn; nothing persists |
| Episodic | Raw logs of past episodes: the ledger and live log, with outcomes | Episodes from the learning pool only (12.3) | Written by code at episode end, with source case, date and hash |
| Semantic | Generalized facts and rules: scenario rules, definitions, how penalties work | Human-written or derived from the learning pool and reviewed by the owner | Versioned files; a change is a new version |
| Procedural | How-to: system prompt, tool-use rules, skill files, workflows | Skill files (exist) and later learned habits | Versioned; a change is a new version and passes the same freeze |

Retrieval is plain code over stored items (filters first, then ranking), with every retrieved item logged. A vector or graph index may come later, only behind the same filters.

### 12.3 How lessons stay out of scored cases

**What may be learned from.** Only episodes from a designated learning pool: cases and generated variants that are never scored and never part of the unseen validation set. Practice worlds (#66) and generated variants (`docs/generation.md`, `lineage.md`) are the source. A dev case can enter the learning pool only if it is removed from scoring for every design that uses that memory.
**Case-disjoint rule.** Each memory item carries the source case and its lineage. Retrieval removes any item whose source is the case being played, any of its variants by lineage, and any case in the unseen set. A run fails closed if provenance is missing.
**Freeze.** Memory is a snapshot with a hash, committed before any scored run and listed in the run's configuration hash. During a scored episode memory is read-only. Writes during a scored episode go to a scratch store that is discarded at the episode's end, so scored episodes do not affect each other. A pre-registered "continual" arm may allow carry-over between scored episodes, as a labelled arm only.
**Order independence.** Running scored episodes in any order gives the same results for a deterministic stub.
**Provider terms.** Episodes from a provider whose terms forbid reuse (the NVIDIA trial terms, internal testing only) are not stored in any memory that could be shared or used as training data.
**Tests.**
- Property: memory hash is unchanged after any number of scored episodes.
- Property: scored results are the same under any ordering of episodes (stub model).
- Property: for any case, retrieval never returns an item from that case, its lineage, or an unseen case.
- Canary test: plant a unique string in an unseen case's data; assert it never appears in memory, prompts, logs or advisor requests.
- Fuzz: poisoned items (answer keys, case ids, injection text, oversize) are rejected at write time or removed at retrieval.
- End to end: a run with memory on and one with memory off through the real interface; the diff is only the retrieved items, all with provenance.
- Measure the effect by ablation (memory on against off, same frozen snapshot) on the unseen set, never on the learning pool.

### 12.4 Breaking the goal into tasks

**Meaning.** The harness part that splits a goal into steps. Here it is a task list built by code from the visible goal: for each order, "deliver the order by its due day" and "keep the recovery budget non-negative", with status (open, at risk, done, cancelled) updated by code from the visible state. It is a checklist of what is due, not advice on what to do, so the harness does not play the game. It differs from the plan, which is the model's prose. Tasks are shown in the per-turn package and in the compacted history.
**Tests.** Property: task status equals the status computed from the visible state; the list depends only on the visible goal and state; no task text contains advice or a number not in the view.
**Before it is built.** Confirm from the staged results that the plan gate and the checklist are not the same effect.

### 12.5 Sub-agents and the rest

Sub-agents, extra forecasters, supplier risk, exception triage, netting, practice worlds, other harnesses as arms and the optimization loop stay in the parts table as LATER with their entry conditions. Code mode, bash and file tools stay OUT for scenario 1 with the reasons given there.
