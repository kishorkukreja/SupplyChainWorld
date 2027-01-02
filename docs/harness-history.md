# The harness, scenario by scenario: what we tried, what happened, what we changed

A running record. It is meant to be read without the code, and to be added to after every run, every harness change and every new scenario. Each claim names its run or pull request (PR). Where a part has no evidence that it helped, the text says so.

All business numbers are PROVISIONAL, needs practitioner value. Practitioner review so far is owner review, not independent. Nothing here claims model ability or training value. Model replies from the NVIDIA route and the contents of the unseen validation cases are deliberately not in this file.

Last updated 2027-01-01. The small test (PR 175) has not run yet; its row is a placeholder.

## 1. Words used

| Word | Meaning |
|---|---|
| Harness | The code around the model: what it is told, which tools it has, what is checked, what is recorded |
| Pi | An off-the-shelf agent program that connects a model to tools. We use it as it comes |
| Basic (`pi_bare`) | Pi with the world's tools and the scoring, and nothing else |
| Full (`full_v1` to `full_v4`) | Basic plus our added parts |
| World | The simulated supply chain. Scenario 1 (S01) is a supplier delay |
| Checker | A separate program that scores a run from the world's record. It does not trust the harness or the simulator's own pass flag |
| Harbor | Sealed containers: each run happens inside one and nothing else gets out |
| Orders met | The benchmark's main score: how many orders were on time and in full, counted per episode. One order per case, except the multitier case, which has two orders of which at most one can be met |

## 2. The current setup (on `main` today)

Profile `full_v4_v9` (PR 173), compared against `pi_bare_v9`. It has never been run on a live model; the small test is its first run.

| Part | What it does | Code state |
|---|---|---|
| Manager | Plain code that picks the next small decision from a fixed list and asks the model only that | Built (PR 136) |
| Planner | The model writes a short plan; now first, before any move | Built (PR 136), reordered in PR 173 |
| Skills | Short written method notes added to a decision's prompt. No numbers in them | Built (PR 136) |
| Four checks (hooks) | Before a move: check the rules. After a move, at day end, on an error: record | Built (stage 2 and 3 PRs, 111 to 118) |
| Calculators | The model can ask for lateness cost, recovery cost, stock, a moving average | Built |
| What-if tool | The model can ask what a buy would do over the next days, from what it can see | Built (PR 155) |
| Adviser | A stronger model (glm5.3) the model can ask, at most 3 times a game | Built (PR 153, live route PR 157) |
| Stop at game end, longer replies, plan first, one decision per turn | Pacing fixes | PR 173 |
| Saved session files | Pi's own logs kept before each container is removed | PR 171 |
| Langfuse export | Turns a finished episode into a trace | Built (PR 141), never run on a real run |
| Sealed containers | Every benchmark run in Harbor | PR 147, PR 156 |

What is still true of this setup: the model holds the tools that play the game (`commit_recovery`, `release_production`, `advance_day`). The manager asks for one decision at a time, but nothing stops the model calling them freely.

## 3. Scenario 1: supplier delay

### 3.1 Timeline

| When | What we tried | Evidence | Result | Why the next step |
|---|---|---|---|---|
| Nov 2026 | A dynamic S01 world and an independent checker, replayable runs | Worlds v0.2 to v0.7; checker v0.6 is the trusted one (project notes) | Scripted baselines pass the checker and replay. Nothing about models yet | Needed real models to find weak spots in the world |
| 2026-11-28 | Six-model stress test, one model at a time, with the old loop (a fixed prompt, six tools, one tool call per turn) | PRs 53, 54; `docs/eval19-3-findings/` | Completed games of 10: sarvam-105b 7, Ernie 9, glm5.3-flash 10, Nemotron 10, DeepSeek 4 (reply cut at the limit). Gemma 4: no data, provider rate limit | The world needed fixes: refuse zero quantity, show lateness, changes-only views (world v0.7, PR 54) |
| 2026-11-30 | Rerun on world v0.7, 60 episodes | PRs 55, 93; `docs/eval19-5-findings/` | Completed 49 of 50 (was 40). Lost to the cap 1 (was 10). Scorecard refusals 0 (was 12) | The world was now stable. The question moved from "is the world sound" to "what does the harness add" |
| 2026-12-29 | Design of a harness on stock Pi, with switches for every part and one rule: add a part only if it can be compared with basic | PR 56 (`docs/harness-v0.8-design.md`) | A design with 22 numbered parts, none built | Build the base first |
| 2026-12-29 to 30 | Basic Pi: pinned Pi, the world as a tool server, a shim that enforces free-only and the spend cap | PRs 105, 106, 107 | Basic Pi finished 10 of 10 for sarvam-105b, glm5.3-flash and Nemotron, 8 of 10 for DeepSeek 1017 (run 3ed5391d2b8b, INR 86). The old loop (eval19-5) had 10, 10, 10 and 9 for the same four | A stable baseline to add parts to |
| 2026-12-30 to 31 | Added parts: context builder and state record, checks and hooks, calculators | PR 111 and the stage 2 and 3 PRs | Built and tested in software. No live comparison yet | A manager to use them |
| 2026-12-31 | Manager, plan, skills, and a small pilot of them | PRs 136, 139; pilot run f26a56d0a561, 42 episodes, INR 26.88 | glm5.3-flash, two runs per arm: the manager with our decision list and skills looked better than basic, a neutral manager no better, the plan worse than the manager alone. Nemotron, six per arm: no visible effect. Too few runs to conclude | Kish chose to switch the parts on by default and benchmark |
| 2026-12-31 | World and checker v0.9: worked examples, `cancelled_by`, the days argument on advance_day, a rate-card checker | PRs 143, 148 | Built. Five cases (`s09-*`) | A final world to benchmark |
| 2026-12-31 | Adviser, what-if tool, final profile `full_v3_v9`, sealed containers, runner, plan | PRs 153, 155, 156, 157, 147, 159, 160, 163 | Built and rehearsed | The final S01 benchmark |
| 2027-01-01 | **Benchmark** run 31475b9c972a: basic against full, 4 models, 5 cases, 3 repeats, 60 pairs, INR 572 | PRs 159, 163 (plan), review PR 170 | Full minus basic on orders met: -0.033 per episode (95 percent interval -0.13 to +0.07). No gain. The owner wanted at least +0.20; the data rule that out for this harness, these models and these cases | Find out why, from the saved records |
| 2027-01-01 | **Review** of that run | PR 170, `docs/reviews/s01-benchmark-2-review.md` | See 3.2 | The fixes in the next row |
| 2027-01-01 | Pacing fix: plan first, one decision at a time, stop when the game ends, longer replies, Pi session files saved | PRs 173, 171 | Built. Not run on a live model | A small test before anything bigger |
| 2027-01-01 | **Small test** (placeholder) | PR 175 (plan only) | Not run. Two models, four cases, 2 repeats, about INR 113. It checks that the parts now act, not who is better | Result goes here |
| 2027-01-01 | **Spec for v1** | PR 176, `docs/harness-next-version-spec.md` | A spec, not built | See section 5 |

### 3.2 What the benchmark found, and the honest status of each part

| Part | What the records show | Did it help? |
|---|---|---|
| Manager | Asked a decision question in 4 of 60 full episodes. The model played the whole game in its first reply, so the manager had no turn | No evidence. It barely ran |
| Planner | Written on day 1 in 4 of 60 episodes, after the game ended in the other 56 | No evidence. It could not have influenced play |
| Adviser | No call is recorded in any full episode (no glm5.3 line in any spending record). Whether the tool was offered to the model live is not confirmed; it was only shown to work with stand-ins | No evidence. Never used |
| Skills, calculators, what-if tool | Pi's own logs, which hold the tool calls, were not saved, so usage is unknown | Unknown |
| Four checks | Invalid actions fell from 14 (basic) to 1 (full); Sarvam's 11 is the whole difference. A move blocked before the world is not counted as invalid, and the blocked counts were not saved, so part of this may be "blocked" rather than "avoided" | The one part with a visible effect, with that caution |
| Overall | Full was lower on net cost in 3 of 4 models and on lateness in 3 of 4, none separable from zero. GLM's orders met fell from 0.53 to 0.33 (4 cells worse, 1 better; my reading, not proven: the measure rewards overspending on fast options) | No |

Other problems found (all in PR 170's review):
- **Timing.** The system prompt told the model to keep acting until the game was complete, so it played every day in its first turn. The manager and plan only get a turn when the model stops early.
- **Cut replies.** Three episodes ended with replies cut at the output limit (4,096 or 8,192 tokens) and were counted as zero.
- **No stop at the end.** One full GLM run finished its game and then made about 150 more calls, none reaching the world: INR 39.19. The world's own record shows the game closed normally and scored 1.
- **Missing logs.** Pi's session files were deleted with each container. The world's records, hook records and the spending ledger were kept.
- **Little room to improve.** One of the five cases cannot be won on time (`s09-alt-cheaper-10d`: 0 of 24 in both arms, and at most 8 of the 12 units can be on time by the due day). Three others sit at or near the ceiling for basic (92, 92 and 83 percent). 26 of 60 pairs ended identical in every measure.
- **Two models not scored:** Qwen4 (provider returned not found) and Gemma 4 (its probe made 30 calls that never reached the world, and was set aside).

### 3.3 What v1 changes (PR 176, a spec, nothing built)

| Problem | What v1 does | How it will be tested |
|---|---|---|
| Model plays the whole game at once | The model has no play tools. It proposes one typed move a turn and only the manager plays it after the checks | Property and fuzz tests that no sequence of model behaviour changes the world twice in a turn; a hostile stub model end to end |
| Bad moves loop | After 3 bad proposals in a day the manager ends the day with no move and records it | Property test on the bound, always-wrong stub |
| Manager and plan never ran | No move before a plan; replan triggers decided by code | Plan written on day 1 in every episode |
| Adviser never asked | The manager calls it: after the first plan, when a buy is projected to be late, and after two bad proposals in a row. At most 3 | Calls never exceed 3 and each has a logged trigger |
| Missing logs | A live log sent to the host as it happens, hash-chained, written before each move | Tamper and crash tests; a resumed run equals an uninterrupted one |
| No stop, cut replies | Stop at game end (done); a cut reply is a bad proposal, not a lost episode | Fuzz with cut replies |
| Little room to improve | A winnable replacement beside the dead case; a measuring script; sealed unseen cases run by fixed rules | See spec sections 8 and 9 |
| Hard to judge | Orders met, share of units on time and net cost side by side; basic, one-step only, then helpers added group by group | Spec section 9 |
| Traces not in Langfuse | Export as the last step of every test run, never affecting the run, never for sealed cases or the NVIDIA route | Spec section 4.14 |

### 3.4 What v1 plus the later parts will look like

Kish's order: build and test v1 first, then add the later parts. The later parts wrap around the same core (the model proposes, plain code plays, a separate checker scores).

| Part | What it does | Why it is not in v1 |
|---|---|---|
| Compaction | Code builds a short view from the record: the goal, the starting state, every move in brief, the state changes and today's position | S01 games are 5 to 10 days, too short to show it matters |
| Memory (working, episodic, semantic, procedural) | Lessons from earlier practice games, frozen before any scored run, and never from the case being scored | Needs a practice pool and freeze rules first (spec section 12.3) |
| Breaking the goal into tasks | A task list built by code from the visible goal (one task per order, plus the budget), with status updated by code | Needs the v1 results to show whether the plan gate already gives the same effect |
| Subagents | Helpers for one side question each, with no right to play | Needs a scenario with separable questions |
| Forecasting | Forecasts of demand or lead time | Needs history, so scenario 2 onwards |

Correction to the earlier plain-language picture: there the model splits the goal into tasks. In the spec the task list is built by code from the visible goal, so the harness does not depend on the model's own breakdown. Lessons that a model drafts from practice games would still go through the same testing on other practice games and the freeze before use. The order (memory and goal breakdown first, the rest with scenario 2) is the coordinator's proposal and is not decided.

## 4. Scenarios 2 to 7

| Scenario | State |
|---|---|
| S02 buying, S03 planning, S04 production | Outlines only. S02 waits until S01 is finished and benchmarked (Kish, 2026-12-31) |
| S05 to S07 | Ideas |

When a scenario is added, copy the S01 layout: a timeline (when, what we tried, evidence, result, why the next step), a table of each harness part with what the records show and whether it helped, and a list of what the next version changes.

## 5. How to add an entry

1. After a run: add a timeline row with the run id and PR, the result in one sentence, and why the next step follows. State the number and the interval, never only "better".
2. After a harness change: add the part to the setup table with its PR, and a row in the "did it help" table. Write "no evidence" until a run shows it.
3. Keep out: keys, hidden scenario data, the contents of unseen cases, and replies from any route whose terms bar distributing outputs.
4. Label every business number PROVISIONAL.


## v1 trial 1 (2027-01-01, run 7a0e4844590b): what the first real model showed

Four games on GLM 5.3 flash, INR 22.27 of the INR 40 stop. Basic: 9 requests, INR 1.36 (short case). One-step: 12 requests, INR 1.36. Full: 17 requests, INR 3.32. Full on a
ten-day case: stopped at the request cap after 63 requests, only 3 of 10 days played. Three faults, none visible with stand-in models, found by reading the saved logs:

1. **Free text refused by Pi's own tool check.** The tool schema limited `reason` to 200 characters. The model wrote longer ones; Pi rejected each call before it reached the manager ("Validation failed ... reason: expected at most 200 characters"), the model retried the same text, and every retry was a model request. Three turns of eight requests each ended in the fallback. The model, not the checks, plan rule or previews, caused it (0 previews, 0 blocked moves). Fix: no length or range keyword in the tool schema; the manager cuts free text in code and still refuses bad moves by plain code.
2. **The adviser was never answered.** The live transport passes only the models of the run plans and the adviser's model is not among them, so each ask was refused (403, "not sent", INR 0) and the game logged 0 adviser calls. The "5 adviser requests" were these refused attempts. Fix: the full arm lets the transport pass its own adviser model and no other.
3. **The request count check counted the adviser twice.** Adviser asks are already among the requests the transport saw. Fix: compare the shim's count with ours directly, and report asked and answered adviser calls separately.

Also fixed: Harbor keeps Pi's session log in the job folder, so the run's own Langfuse export found none; the session directory is now taken from the job folder.

A general guard was added after the diagnosis: three tool calls refused in a row inside Pi (any cause, not only length) end the turn, and the normal bad-proposal, adviser and fallback rules act. Tested with a refusal that is not about length (a quantity written as a word): without the guard the turn ran to the eight-request cap.
