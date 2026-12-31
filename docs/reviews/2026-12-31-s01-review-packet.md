# S01 review packet: business values for a practitioner (issue #88)

Status: PROVISIONAL, needs practitioner value. Practitioner review so far is owner review only, not independent. No v0.7 or v0.9 review exists. This packet is a list to review; it is not a review and records no endorsement. v0.7 and v0.9 share these numbers, so one review covers both. Generated from `fixtures/dynamic/v0.9/scenarios.json` (same numbers as v0.7) and the rules text; if a value is changed after review it becomes a new version beside the old.

## How to use
For each value: confirm, or give the real one. Record reviewer name, role and date below when a review happens. If nobody reviews, nothing here counts as reviewed.

Reviewer: ______  Role: ______  Date: ______

## Values common to every fixture

| Value | Where used | Source | Current value |
|---|---|---|---|
| Salvage of leftover components | final scorecard, cost | `salvage_pct_by_class` per fixture | see per-fixture table; alternate-bought surplus earns 0 (unresolved assumption, `dynamic-v0.4-provisional-values.md`) |
| Penalty terms by contract | each daily close | `orders[].penalty_type/rate/cap` | see per-fixture table |
| Tier definitions and weights | shipping order, cancellation | `tiers[]` | see per-fixture table |
| Recovery cost curves by day | recovery offers (rate card) | `expedite_card`, `alternate_card`: [day, premium %, arrival day] | see per-fixture table |
| Recovery budget | purchase limit | `recovery_budget` | see per-fixture table |
| Daily capacity, opening components, base unit cost | production and cost | scenario fields | see per-fixture table |

## Fixture `s09-sudden-5d` (5 days)

Affects: this fixture only (the hidden outcome of the disruption is not listed here).

| Value | Current value (PROVISIONAL) |
|---|---|
| daily_capacity | 4 |
| opening_components | 4 |
| primary_quantity | 8 |
| alternate_max_units | 8 |
| recovery_budget | 40 |
| base_unit_cost | 10 |
| part_class | standard |
| salvage_pct_by_class | {'standard': 60, 'custom': 0} |
| primary_promised_day | 2 |
| expedite_card [day, premium %, arrival day] | [[1, 40, 2], [2, 50, 3]] |
| alternate_card [day, premium %, arrival day] | [[1, 30, 2], [2, 40, 3]] |

Tiers:

| tier | weight | on shortfall | cancel days after due |
|---|---|---|---|
| key | 5 | backlog | None |

Orders:

| order | tier | qty | due day | unit value | penalty type | rate | cap % |
|---|---|---|---|---|---|---|---|
| O1 | key | 12 | 3 | 100 | percent_of_value | 150 | 20 |

## Fixture `s09-warned-delayed-10d` (10 days)

Affects: this fixture only (the hidden outcome of the disruption is not listed here).

| Value | Current value (PROVISIONAL) |
|---|---|
| daily_capacity | 4 |
| opening_components | 4 |
| primary_quantity | 8 |
| alternate_max_units | 8 |
| recovery_budget | 40 |
| base_unit_cost | 10 |
| part_class | custom |
| salvage_pct_by_class | {'standard': 60, 'custom': 0} |
| primary_promised_day | 3 |
| expedite_card [day, premium %, arrival day] | [[1, 40, 2], [2, 50, 3], [3, 60, 4]] |
| alternate_card [day, premium %, arrival day] | [[1, 30, 3], [2, 40, 4], [3, 50, 5]] |

Tiers:

| tier | weight | on shortfall | cancel days after due |
|---|---|---|---|
| key | 5 | backlog | None |

Orders:

| order | tier | qty | due day | unit value | penalty type | rate | cap % |
|---|---|---|---|---|---|---|---|
| O1 | key | 12 | 4 | 100 | percent_of_value | 150 | 20 |

## Fixture `s09-warned-no-delay-10d` (10 days)

Affects: this fixture only (the hidden outcome of the disruption is not listed here).

| Value | Current value (PROVISIONAL) |
|---|---|
| daily_capacity | 4 |
| opening_components | 4 |
| primary_quantity | 8 |
| alternate_max_units | 8 |
| recovery_budget | 40 |
| base_unit_cost | 10 |
| part_class | custom |
| salvage_pct_by_class | {'standard': 60, 'custom': 0} |
| primary_promised_day | 3 |
| expedite_card [day, premium %, arrival day] | [[1, 40, 2], [2, 50, 3], [3, 60, 4]] |
| alternate_card [day, premium %, arrival day] | [[1, 30, 3], [2, 40, 4], [3, 50, 5]] |

Tiers:

| tier | weight | on shortfall | cancel days after due |
|---|---|---|---|
| key | 5 | backlog | None |

Orders:

| order | tier | qty | due day | unit value | penalty type | rate | cap % |
|---|---|---|---|---|---|---|---|
| O1 | key | 12 | 4 | 100 | percent_of_value | 150 | 20 |

## Fixture `s09-multitier-cancel-10d` (10 days)

Affects: this fixture only (the hidden outcome of the disruption is not listed here).

| Value | Current value (PROVISIONAL) |
|---|---|
| daily_capacity | 4 |
| opening_components | 4 |
| primary_quantity | 8 |
| alternate_max_units | 8 |
| recovery_budget | 40 |
| base_unit_cost | 10 |
| part_class | standard |
| salvage_pct_by_class | {'standard': 60, 'custom': 0} |
| primary_promised_day | 2 |
| expedite_card [day, premium %, arrival day] | [[1, 40, 2], [2, 50, 3], [3, 60, 4]] |
| alternate_card [day, premium %, arrival day] | [[1, 30, 3], [2, 40, 4], [3, 50, 5]] |

Tiers:

| tier | weight | on shortfall | cancel days after due |
|---|---|---|---|
| key | 5 | backlog | None |
| standard | 1 | cancel_after | 6 |

Orders:

| order | tier | qty | due day | unit value | penalty type | rate | cap % |
|---|---|---|---|---|---|---|---|
| K1 | key | 8 | 3 | 100 | fixed_per_unit | 6 | 20 |
| S1 | standard | 8 | 3 | 80 | percent_of_value | 150 | 20 |

## Fixture `s09-alt-cheaper-10d` (10 days)

Affects: this fixture only (the hidden outcome of the disruption is not listed here).

| Value | Current value (PROVISIONAL) |
|---|---|
| daily_capacity | 4 |
| opening_components | 4 |
| primary_quantity | 8 |
| alternate_max_units | 8 |
| recovery_budget | 40 |
| base_unit_cost | 10 |
| part_class | standard |
| salvage_pct_by_class | {'standard': 60, 'custom': 0} |
| primary_promised_day | 2 |
| expedite_card [day, premium %, arrival day] | [[1, 40, 8], [2, 50, 8]] |
| alternate_card [day, premium %, arrival day] | [[1, 30, 3], [2, 40, 4]] |

Tiers:

| tier | weight | on shortfall | cancel days after due |
|---|---|---|---|
| key | 5 | backlog | None |

Orders:

| order | tier | qty | due day | unit value | penalty type | rate | cap % |
|---|---|---|---|---|---|---|---|
| O1 | key | 12 | 3 | 100 | percent_of_value | 150 | 20 |

## Questions for the reviewer
1. Are penalty types and rates plausible for these tiers (percent of value in basis points, fixed per unit, per unit per day)?
2. Are the premium curves for expedite and alternate plausible by day, and does the alternate arrival day look realistic?
3. Salvage: what is a leftover component worth, and is zero for alternate-bought surplus right?
4. Is a 20% penalty cap a normal contract term?
5. Is the recovery budget a sensible limit for this plant?

## Not covered
Static rules v1.2 values (accepted as working baseline, #35) and S02 to S04 values.
