# S01 small test, run e3b4dc558f67: results against the conditions set before the run

Status: a recount from the saved records (rows.jsonl, result.json, and the episode folders the Harbor thread saved: Pi session files, the manager's own summary, the world's hook events). No model call. Plan: `plan_s01_small_1.json` (hash c22680a5…a033), issue #174. Numbers: `docs/reviews/s01-small-test-1-numbers.json`, made by `scripts/analysis_s01_small_test.py`. Only counts are quoted here, no model replies. Business numbers are PROVISIONAL, needs practitioner value. This is a test of mechanics on two models and 8 paired games each. It cannot show that the full harness is better or worse, and it says nothing about model ability.

## Result in one paragraph

The plan-first profile (`full_v4_v9`) did what it was built to do for GLM flash (one decision at a time, the manager asked 14 decisions a game) and only partly for Nemotron (it ran ahead inside its decision in 7 of 8 games). On delivery it was equal for GLM flash (5 of 8 games met the key order, same as plain Pi) and ahead for Nemotron (8 of 8 against 6 of 8), but the Nemotron gap is two games. The adviser was never asked, so one go-further condition fails outright, and one reply was cut at the ceiling, in the plain arm. GLM flash cost 4.1 times as much in the full arm (INR 69.4 against 17.0) and delivered no more. By the conditions we wrote down in advance, this does not justify a bigger run as it stands.

## Go-further conditions, as written in the plan

| Condition | Result | Met |
|---|---|---|
| 1. Plan written on day 1 in at least 90 percent of full-arm games | 15 of 16 (GLM 7 of 8, Nemotron 8 of 8). In the one miss the model played the whole game inside the first message, so no plan was kept and the manager asked 0 decisions. | Yes pooled (94 percent), not for GLM alone (88 percent) |
| 2a. The manager asks at least one decision in every full-arm game | 15 of 16 (the same GLM game asked none) | No, by one game |
| 2b. At least one adviser call across the full-arm games | 0 calls in 16 games. No `ask_advisor` call in any Pi session, and the Sarvam ledger holds no `glm5.3` request, only `glm5.3-flash`. | No |
| 3. No reply of either arm cut at the reply ceiling | 1 reply cut at the 16,384-token ceiling, in a plain-Pi GLM game (multitier-cancel, repeat 1). None in the full arm. | No, by one reply |
| 4. Full not worse than plain Pi by more than 0.25 orders met, per model | GLM 0.00, Nemotron +0.25 (paired means over 8 pairs) | Yes |

## Delivery, share of units on time, and cost, side by side

Per model, 8 games per arm (4 cases, 2 repeats). "Orders met" counts games where the key order was delivered on time and in full. INR is Sarvam spend as the ledger counts it; Nemotron is the free route.

| Model | Arm | Orders met | Units on time | Mean net cost | Mean unit-days late | INR | Requests |
|---|---|---|---|---|---|---|---|
| GLM 5.3 flash | plain Pi | 5 of 8 | 73.1% | 27.9 | 6.0 | 17.00 | 84 |
| GLM 5.3 flash | full | 5 of 8 | 69.2% | 22.3 | 8.0 | 69.37 | 221 |
| Nemotron 3 Ultra | plain Pi | 6 of 8 | 76.9% | 32.4 | 10.5 | 0 | 91 |
| Nemotron 3 Ultra | full | 8 of 8 | 92.3% | 29.0 | 3.0 | 0 | 141 |

Pooled over the two models (the plan's primary measure): full minus plain = +0.125 orders met, 95 percent interval -0.125 to +0.375. The verdict is "inconclusive" by construction, because the plan needs at least four models.

## Per case (two repeats each)

Orders met out of 2 / share of units on time / mean net cost. `s09-alt-cheaper-10d` was left out because on-time-in-full cannot be reached there.

| Case | GLM plain | GLM full | Nemotron plain | Nemotron full |
|---|---|---|---|---|
| sudden, 5 days | 0 / 50% / 30 | 1 / 67% / 21 | 1 / 67% / 28.5 | 2 / 100% / 24 |
| warned, delayed | 1 / 83% / 35 | 0 / 50% / 29 | 1 / 83% / 36 | 2 / 100% / 40 |
| warned, no delay | 2 / 100% / 0 | 2 / 100% / 0 | 2 / 100% / 8 | 2 / 100% / 6 |
| multitier, cancel | 2 / 63% / 46.5 | 2 / 63% / 39 | 2 / 63% / 57 | 2 / 75% / 46 |

GLM flash lost the warned-delayed case in the full arm (0 of 2 against 1 of 2) and gained on the sudden case (1 against 0). Nemotron gained on the sudden and warned-delayed cases. Each of those is one or two games.

## Which parts were really used during the game (from the saved Pi sessions and the manager's own count)

| Part | GLM flash, 8 full games | Nemotron, 8 full games |
|---|---|---|
| Plan written on day 1 | 7 | 8 |
| Manager decisions asked | 113 (14 a game) | 41 (5 a game) |
| Tool calls made outside the decision they were asked in | 0 | 44, in 7 of 8 games |
| Games with a calculator or what-if call | 5 (what-if 8 calls, lateness 4) | 5 (what-if 4, lateness 3, recovery cost 3) |
| Adviser asked | 0 | 0 |
| After-action checks run / refused | 97 / 0 | 90 / 0 |

So the manager and plan worked as designed for GLM flash. Nemotron often answered one decision by playing several days, which the harness allows but which defeats the one-decision-at-a-time pacing. The calculators and what-if tool were used in 10 of 16 games, modestly. The adviser is offered in the decision lists but no model used it, so everything about it is still untested. The skills (markdown notes shown to the model) cannot be separated from the decision text in these records, so their effect is unknown.

## Why GLM flash cost about four times as much without delivering more

The full arm made 2.6 times the requests (221 against 84) and each request carried twice the context (18,800 prompt tokens on average against 9,300), so it sent 5.3 times the input tokens (4.16 million against 0.78 million). Output was smaller (58,600 tokens against 84,700). Input is most of the bill at Sarvam's prices for this model (13.5 per million input tokens against 45 per million output), so the cost follows the input. The extra requests come from one or more requests per decision (up to 18 decisions in a 10-day game). The longer context is most likely the plan and each decision's message being carried in the conversation Pi resends every time; I have not checked that in the session files. The adviser adds nothing (no calls). That accounts for the cost. Why the extra work did not deliver more for GLM flash is not in the counts: the records show what it did, not why, and I did not read the games move by move. Two games decide the difference on that model, so it may be noise.

## What this can and cannot say

- 8 pairs per model cannot prove a gain or a loss. Plain Pi itself flipped between repeats of the same case (Nemotron plain met the sudden case once in two tries), so the two-game Nemotron lead is well inside that noise.
- It does show that the parts run as designed for one model, that they cost real money (4 times on GLM flash), and that neither model used the adviser.
- The Nemotron games ran on the OpenRouter free route; the Harbor thread keeps its episode records in an internal-only file, and this note quotes counts only.

## Suggested next steps (for Kish to choose)

1. Fix what the conditions flagged before spending more: make the model stay inside one decision (for Nemotron), and find out why nobody asks the adviser (for example, say in the decision text when to ask, or drop the adviser for now and save its cost).
2. Cut the full arm's cost before a bigger run: the plan block is resent every request. Shorter decision messages would cut the input; by how much is a guess until tried.
3. Only then repeat with more models and repeats, with the extension rule already in the benchmark plan.
