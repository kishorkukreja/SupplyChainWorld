# Harness stage 4: manager, plan and skills (issue #60)

Design: `docs/harness-v0.8-design.md` 5.1, 5.3, 5.6 and 5.21. All world numbers are PROVISIONAL, needs practitioner value. No model call was made in this change. Nothing here says anything about model ability.

## What is built

Three switches, off by default, in `src/supplychainworld/harness_manager.py`. They sit beside `harness_config.py`, which is bound into committed run plans and is not edited. With all three off, `build_stage4_config` returns exactly the Pi bare configuration (same hash, pinned by a test).

| Switch | Settings | What it does |
|---|---|---|
| `manager` | off, on | Fixed code asks one small decision at a time from a fixed decision list, each as its own prompt with only the facts that decision needs. Needs `state_record=on`. |
| `plan` | off, start_only, start_plus_weekly | The model writes a short prose plan. The harness cuts it to 1200 characters, scans it, hashes it and puts it in later decision prompts. A plan that fails the leak scan is dropped and not stored. Needs the manager. |
| `skills` | off, on | Method and rules notes, listed per decision, put in that decision's prompt. Needs the manager. |

Plan and skills without the manager are refused (`NotBuiltYet`); they are not built as stand-alone arms.

## The decision list (data, S01 supplier delay)

`harness/pi/manager/decisions_s01.json`. In order each day: `check_delay` (first day, or when a new signal or notice appeared), `recovery_purchase` (an alert is visible, an offer is open today, recovery budget is left, open demand is not yet covered), `production_release` (components on hand, open demand not covered, nothing released today), `advance` (always, closes the day).

The manager is deterministic code over visible state. It never reads model text. The list encodes supply chain judgment (that these four decisions exist and when each is due), so a good score partly measures whoever wrote the list. Written by Claude from the S01 rules text; owner review only, not reviewed by a practitioner. Each run reports which decisions were asked (`decisions.jsonl`, a summary of counts).

## Skills

`harness/pi/manager/skills/*.md`: delay-handling, penalty-rules, recovery-method, production-method. Method and rules only. A test scans them for any digit and for every number in every S01 fixture, and for hidden markers.

Why not Pi's own skill loader: Pi reads a skill body with its file tool, and Pi bare has no file tool. So the manager inlines the skills a decision lists. This departs from the issue text ("no skills loader to write"); it is about 30 lines.

## Limits (stated, not hidden)

- A decision's tool list is a request, not a lock. A call outside it is counted (`off_decision_calls`), not blocked. Blocking would change the world server files that committed run plans bind.
- The plan is measured as present and hashed, not as followed. No drift metric exists yet.
- On a five-day horizon a weekly replan never fires.
- The Pi bare system prompt says "do not reply in prose"; plan and "done" replies are the stated exception in the decision prompt. A model that obeys the system prompt literally will skip the plan; the log shows it as `kept: false, why: empty`.
- Pi keeps the whole conversation, so the small decision prompt sits on top of the full history. The manager changes what is asked, not what is remembered.

## Choices made on open questions (easy to change)

- Q6 scope: build all three, pilot small before any full test.
- Q7 repeats and allowance: not fixed here. A pilot plan is a separate PR.
- Who writes and reviews the decision list and skills: Claude drafts, Kish reviews as owner. They are labelled PROVISIONAL.

## Tests

`tests/test_harness_manager.py`: property tests (random policies against the real world: record equals world view, every day closes, no decision asked twice a day, prompts leak-free), fuzz (malformed decision lists, plan text, odd events, a broken reply), whole episodes on all five fixtures with the independent checker and replay, and one episode through stock Pi with a mock model at the network edge. Browser tests: not needed, no page changed.

## How much do the list and the skills give away?

A better score with the manager could come from our hints, not from asking small questions. What is in them, checked against the Pi bare system prompt (`harness/pi/bare/system_prompt_v8.txt`):

- **Decision list.** It gives the order of work in a day and when each step is worth asking: recovery only once an alert is visible (the rules already say recovery is refused before that), production only with components on hand and open demand (the rules refuse a release otherwise). So most of the list restates the rules. The new content is the cadence: it makes the model ask "do I need recovery today?" every day an offer is open, which a bare model may skip. That is the part we are testing, but it is also a hint.
- **Skills.** Mostly the rules text again (penalty arithmetic, what expedite and alternate mean). Three lines are real advice beyond the rules: compare the penalty saved with the premium, do not buy more than open demand can use, and take the smallest of capacity, components and open demand when releasing. That is method any practitioner would give, but it moves scores. No fixture number, no fixture answer, no hidden value is in any skill (scanned).
- **Not given away:** whether this fixture's delay happens, how long, which supplier or quantity is best, any hidden parameter.

## A way to tell the effect of the manager from the effect of our hints

A control decision list, `decisions_s01_neutral.json`: same decisions, same due rules, same allowed tools, generic questions, no facts slice, no skills (a test pins that it differs only in wording, slice and skills). Pilot arms, same models and fixtures:

| Arm | Compared with | What the difference shows |
|---|---|---|
| Pi bare | | the baseline |
| manager, neutral list | Pi bare | asking one thing at a time, with no domain wording |
| manager, S01 list | neutral list | the domain wording of the list |
| manager, S01 list, plan | S01 list | the plan |
| manager, S01 list, skills | S01 list | the skills (method advice) |

Skills have no neutral twin: a same-length placebo text would be a guess at what "neutral" means. The skills arm is therefore reported as "skills as written", never as "skills in general".

## The pilot (driver built, plan not yet hashed)

Five arms (`harness_pilot.ARMS`): Pi bare, manager with the neutral control list, manager with the S01 list, plus the plan, plus the skills. Two models: glm5.3-flash (Sarvam, 2 fixtures, 1 repeat) and nemotron-3-ultra (free, 3 fixtures, 2 repeats). Expected Sarvam spend about INR 78. The run has no limit of its own (the owner removed run limits); the INR 10000 total stays. The managed cost factor (3.5 times a bare episode) is an assumption; the existing checkpoint pauses the run if the Sarvam model costs over 1.5 times its estimate.

`harness_pilot.PilotRun` reuses the committed driver `harness_bare_run.Run` (claim, push after every episode, resume, probe, integrity and breaker stops) and adds the arm to every step and row, a check before every episode that the pilot files are unchanged, and a descriptive result in place of the bare-check verdict. The bare arm runs the unchanged `harness_bare_episode.run_episode`, so it is the same path as the earlier bare runs. A managed arm sends the same first message as the bare arm.

Reported per arm and model: completed episodes, invalid actions, mean net cost, unit-days late and OTIF orders met, and the paired difference for each committed comparison. No verdict, no test: two to six cells per arm cannot support one.

A finding from building it: the control list first still named the domain through the decision name and the tool names in the prompt. It now shows "step 1..4" and "the world tools" (the last step still names advance_day, as the system prompt does), and a test checks the control prompts for domain words.

To launch: the plan is committed on its own (after the stop-reasons PR lands, so its hash is set once), it is added to the launch gate's list of plans, the owner's go file names its hash, and `scripts/harness_pilot_run.py` starts it. This change does not do those steps.
