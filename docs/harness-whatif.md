# The what-if tool (S01, issue #60)

`calc_whatif` is a read-only tool of the full harness. The model gives today's buys and a production plan; the tool plays the world's
close-of-day rules forward on a copy of the **visible** state and returns, day by day, what arrives, what is produced and shipped,
the penalties and cancellations, and the totals at the end (recovery spend, penalties, salvage credit, net cost, on-time-in-full per order).

* **It proposes nothing.** There is no search and no "best plan". The solver that would propose a plan is left out on purpose: it would
  solve the test for the model. The model decides; the tool does arithmetic it asked for.
* **It cannot see the future.** It assumes every arrival day in the visible state holds, and says so in every answer. A delay that has
  not been announced yet is not in it (a test shows the projection of a warned run still has the primary lot arriving on its promised day).
* **No hidden data.** It reads the same view the agent reads (`clock`, `state`, `rules`); a test checks the answer is the same from that
  view alone and that no hidden scenario key appears.
* **Same arithmetic as the world.** Production, shipping in tier-weight order, penalties (percent of value in basis points, fixed per unit
  on the due day, per unit per day) with the cap, cancel-after and the alternate-surplus salvage rule, whole USD rounded down. A property
  test replays random buys and production plans, from random days after the notice, in the real S01 v0.9 world and compares every day's
  production, shipments, penalties and cancellations, and the final spend, penalties, salvage, net cost, stock and on-time-in-full.
* **A release the world would refuse** (over capacity, material or open demand) is treated as nothing released and listed in `issues`.

Switch: `domain_tools=calculators_whatif` (the level 0 calculators plus this tool). Final S01 profile with every built part on:
**`full_v3_v9`** = `full_v2_v9` (manager, start plan, skills, four hooks, calculators, advisor on request) + the what-if tool.
`full_v2_v9` and `full_v2_stuck_v9` stay as they are for comparison. All numbers it returns are arithmetic on the visible rules and
are PROVISIONAL, needs practitioner value.
