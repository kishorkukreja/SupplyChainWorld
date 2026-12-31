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
