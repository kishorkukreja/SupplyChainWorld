# v1 harness comparison plan (DRAFT for Kish; nothing has run)

Status: a plan only. No live model has played v1. Every number below marked PROVISIONAL is an estimate, needs practitioner value where it is a business number, and needs Kish's yes on the cost before anything is launched. Cost goes to Kish first (standing rule). Unseen cases are not part of this test; section 7 says when they are opened.

## 1. The question
Does the full v1 harness deliver more orders on time than the basic harness, and does each added part earn its cost? Three arms, same models, same cases, same limits, same logs:

| Arm | Profile | What it is |
|---|---|---|
| A. Basic | `pi_bare_v9` | Plain Pi with the world's tools, given the same reply limit, stop rule and logs as v1 (the fix the small test called for). |
| B. One move only | `onestep_v9` | Propose-only, manager plays, four checks, fallback, live log. No plan, no helpers. Shows what the lock alone is worth. |
| C. Full v1 | `full_v5_v9` | Plan first, preview on every buy, skills, sums, manager-triggered adviser. |

Comparisons made: C against A (the headline), C against B (do the parts earn anything beyond the lock), B against A (is the lock alone enough). Stage two, only if C beats B: ablations one part at a time from `planned_v9` (`previewed_v9`, `skilled_v9`, `summed_v9`, `advised_v9`), keeping a part only if scores improve. If C does not beat B, the parts are not added.

## 2. Cases
Only two of the five public S01 cases leave real room (measured with no model): `s09-warned-delayed-10d` and `s09-multitier-cancel-10d` (at most 1 of its 2 orders can be met). `s09-alt-cheaper-10d` cannot be won, `s09-warned-no-delay-10d` is won by doing nothing, and on `s09-sudden-5d` the provisional penalties make doing nothing cheaper than meeting the order. Plan: the two room cases plus `s09-alt-cheaper-winnable-10d` once PR 179 is merged (three cases). The other three stay out of the comparison and are reported separately as sanity checks only.

## 3. Models
`glm5.3-flash` (paid, Sarvam) and `nemotron-3-ultra` (free route, withheld from Langfuse). These are the two the small test used, so the new numbers are comparable with it. More models cost more and are not needed for the first answer.

## 4. How many repeats (the 0.20 question)
Kish chose 0.20 (20 more orders met per 100 runs) as the smallest difference worth acting on. From the last benchmark's 42 paired episodes on the room-bearing cases (full against basic, same model, case and repeat), the paired difference in the share of orders met had a mean of -0.06 and a standard deviation of about 0.38 to 0.43. With two-sided 5 percent and 80 percent power, the number of independent pairs needed for 0.20 is (2.8 x sd / 0.20) squared, which is 28 to 36. Pairs from the same model and case are not independent, so I plan for a design effect of about 1.5, giving about 42 to 54 pairs per comparison.

- **Plan: 2 models x 3 cases x 8 repeats = 48 pairs per comparison, 144 episodes in all (48 per arm).**
- At 48 pairs the smallest difference reliably detected is about 0.15 (independent) to 0.19 (with the design effect). So 0.20 is detectable, and 0.10 is not. **One model alone** (24 pairs) detects only about 0.22 to 0.27, so a single model could show a large effect but not a 0.20 one, and a per-model or per-case statement is out of reach (8 pairs per cell detects about 0.4). The 48 only pool the two models, so the answer is "across these two models and three cases", not "for either one". The small test had 8 pairs per model, which could only detect about 0.4, so it was inconclusive by design.
- The share of units on time has a smaller spread (sd about 0.22 to 0.28), so it needs only about 9 to 15 pairs for 0.20 and will usually be the first measure to show a move. Net cost is reported but not powered here: its spread is about $13 to $14, and its penalties are provisional.
- Limit of this calculation: it rests on one earlier benchmark, a different harness, and a spread that is itself an estimate. If the first 24 pairs show a much larger spread, the plan is to say so and stop for Kish rather than add runs silently.

## 5. What is measured
Side by side, for every arm and comparison, never blended: (1) orders met on time, as the count per episode and the share of possible orders; (2) share of units delivered on time; (3) net cost in dollars (PROVISIONAL penalties). Judged in that order. Beside them, for the cost of the harness itself: model requests per game, input size per game, rupees per game, bad proposals, blocks, fallbacks, advisor calls, previews, and whether the game stopped at the end on its own.

Input size needs care. The rehearsal table's "input characters" is only the decision messages (about 19,000 to 40,000 characters a game). Pi resends the whole conversation each request, so what the provider sees is larger: in rehearsal the request bodies summed to about 0.38 million characters for a 5-day game and 0.94 to 1.26 million for a 10-day game, and the last request of a 10-day game was 53,000 to 73,000 characters. Skills add roughly 30 percent to that. The real input grows with the square of the game length, which is the mechanism behind the small test's 5.3 times input for GLM. The comparison reports the provider-side token counts, not the decision message size.

Decision rules, fixed before any run (thresholds marked need Kish's or a practitioner's value). Statistic: the paired difference per (model, case, repeat), with a 95 percent interval from a paired bootstrap stratified by model and case (resampling episodes inside each cell; six cells are too few to resample the cells themselves).

**Which comparison is the main one.** The main (primary) comparison is **full v1 (C) against basic (A) on delivery**. It answers the question Kish asked: does the new harness deliver more than the basic one. The other two are handled in a fixed order, so the chance of a false claim stays at 5 percent without splitting it:
1. C against A on delivery. If it does not pass, the test stops there: the other two are shown with their intervals and nothing is claimed from them.
2. Only if 1 passes: C against B on delivery, which says whether the added parts earn anything beyond the one-move lock. If C does not beat B, the parts are not kept and the lock alone is the result.
3. B against A is never a claim; it is shown to explain where a gain came from.

**Delivery (the gate).** A comparison passes if the mean difference in orders met is at least +0.20 and its 95 percent interval excludes zero. If the top of the interval is below +0.20, the report says "a 0.20 gain is ruled out for this setup". Anything between is inconclusive and is reported with its interval, never as a win or a loss.

**Service level (share of units on time) and cost are guardrails, not gates.** I first proposed "the interval's lower end no worse than -0.05". Checked against the old benchmark's spread (sd 0.28 for the unit share, so the 95 percent half-width at 48 pairs with the 1.5 design effect is about 0.10), that rule passes only 17 percent of the time when full v1 is exactly as good as basic, and 86 percent when it is truly 0.10 better: it cannot be decided at this size. The rule the test can decide is "not clearly worse": a guardrail fails only if the top of the interval is below zero (units on time clearly lower). It catches a true drop of about 0.15 or more (about 86 percent of the time), a drop of 0.10 about half the time, and nothing smaller. Cost is the same: it fails only if the bottom of the interval is above zero (clearly dearer); with a spread of about $13 a game the half-width is about $5, so only a cost rise above that can be seen. A guardrail that does not fail is reported as "no clear harm seen", never as "no worse". Rupee cost of the harness itself is reported beside them for Kish to weigh.

The checker is the independent one; a self-reported pass is never used.

## 6. Cost (PROVISIONAL, for Kish's yes; not yet approved)
Unit costs are estimates from the small test (GLM basic about 2 rupees an episode; the old full harness about 8.6) and the last benchmark (DeepSeek and GLM full about 1.7 to 2.3 times basic). v1 has fewer requests than the old full harness but carries more in each, and skills add input, so I set C near the old full harness plus 30 percent.

| Item | Episodes | Rupees each (expected) | Expected | Worst case (2x) |
|---|---|---|---|---|
| GLM, A basic | 24 | 2 | 50 | 100 |
| GLM, B one move | 24 | 5 | 120 | 240 |
| GLM, C full v1 (incl. adviser, up to 3 calls at about 1.4) | 24 | 11 | 264 | 530 |
| Nemotron, all arms (free route) | 72 | 0 | 0 | 0 |
| Probes and retries (10 percent) | | | about 45 | about 90 |
| **Total** | 144 | | **about 480** | **about 960** |

Spend stays under the INR 10,000 total and is counted in `config/sarvam_total_ledger.jsonl`. A pause at 1.5 times the expected total (about 720) goes to Kish, as does any change to the models, cases, repeats or arms. Time: about 10 to 12 hours run one at a time; the parallel runner (issue 161) would cut that.

The single biggest lever on this cost is not a part but the growing conversation. A profile that starts a fresh Pi session each day, carrying only the plan and the visible facts, would make input roughly linear in game length. It changes what the model remembers, so it is a separate arm or profile, not a silent change. It is not built. Recommendation: build it as `fresh_v9` only if the first 24 GLM pairs show input cost is what blocks the comparison.

## 7. Unseen cases
The frozen design (profile, limits, skills and their hashes) is locked and committed before the unseen set is opened. The set is opened at most twice per frozen design, by the benchmark thread only, in the separate environment, with Sarvam models only and no Langfuse. Pass mark: set by Kish before the first opening; this plan proposes "no worse than basic on orders met by more than 0.10, and at least the public gain", to be confirmed. Only aggregates leave the environment.

## 8. Before launch (checklist, nothing started)
1. Kish approves the cost and the arms in section 6.
2. Confirm the basic arm has the same reply limit, stop rule and saved logs as v1 (I have not checked which of the three `pi_bare_v9` already has; the small test's basic arm had the longer reply limit and saved logs, but a stop rule at game end needs checking). Fix any gap before launch so the comparison is fair.
3. Winnable case merged (PR 179); the frozen design's configuration hash and the price table read again on the day.
4. The v1 run script calls `langfuse_run_export.report_after_run` itself, NVIDIA rows withheld.
5. A rehearsal in Harbor with stand-ins shows the parts act during the game (plan on day 1, previews, adviser calls, stop at the end).
6. A new committed plan file with its hash, as for earlier runs.

## 9. What this does not show
Software tests and a 144-episode comparison say nothing about models in general. Business numbers are provisional and reviewed only by the owner. Two models and three cases are a narrow test bed.
