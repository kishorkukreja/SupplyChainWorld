---
name: penalty-rules
use_when: You need to compare the cost of recovery with the cost of being late.
---
Read the penalty terms of each order in the rules before you compare costs. The three penalty types are charged differently.

- percent_of_value: the rate is in basis points, one hundredth of one percent. Each late day costs the undelivered units times the unit value times the rate, divided by ten thousand, rounded down to whole dollars.
- fixed_per_unit: the rate is charged once per undelivered unit, at the close of the due day only.
- per_unit_per_day: the rate is charged per undelivered unit for every day the order is still short, from the due day on.

A penalty cap, when shown, is a whole percent of the full order value, and the penalties of one order add up to at most that. A null cap means none. A tier that cancels undelivered units after some days stops further penalty on those units, and the units are never delivered.

Method: for each order, estimate the penalty if no recovery is bought, honouring the type, the days late and the cap. Compare that with the recovery premium for the units that would fix it. Buy recovery only where the saving is larger than the premium, and keep within the recovery budget.
