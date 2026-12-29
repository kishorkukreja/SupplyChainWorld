# Tool text review, arm `tool_set=v0.8_described` (issue #113)

For Kish. Everything below is the text the model sees for each of the six tools, before (v0.8, what runs today) and after (`v0.8_described`, new, off by default). PROVISIONAL: wording moves scores, so this is a separate arm to be compared, not an improvement we claim.

## What changed, in plain words

1. **Repeated text removed.** The tool descriptions copied the plant rules that the system prompt already states word for word (read_state alone carried about 5 KB of them). A sentence is removed only when it is word for word in the system prompt, which the model sees on every request. A test checks every removed sentence against the prompt. The first sentence of each tool stays.
2. **A unit line and an example call added** to every tool, so the model sees what a good call looks like and what unit a number is in.
3. **The `action_id` field is stricter:** 1 to 64 characters. Before, the world refused an empty id and accepted any length; now Pi refuses both before the world sees the call (checked with real Pi). The world and the checker are unchanged; the rules of the plant are unchanged.

What did not change: the system prompt, the tool names, the argument names, which arguments are required, the enum values and minimums, the world, the checker, the transcript.

## `read_state`

**Before** (4473 characters):

> Read the visible plant state (optionally one section). Returns the complete current view, not a change. Does not advance time. Only the listed tools, the listed argument names and the listed read sections exist; arguments must be a JSON object; unknown tools, extra arguments and requests for hidden or future state are refused. Each day has three steps: at day opening lots arrive and any signal or notice appears; then you act (commit recovery, release production); then advance_day closes the day, in this order: production completes, goods ship, penalties and cancellations are assessed. A lot whose arrival_day is today has already arrived when you act: its units are in component_on_hand at day opening and a release made today can use them. A release made today is built at the close of today: the components leave component_on_hand and the finished goods enter finished_on_hand at that close, before shipping, so they can ship at the same close. An order is shipped only from the close of its due_day on, and at every close after that while it is still open; goods are never shipped before the due day, even if they are on hand. At each close the due orders are served in this sequence: highest tier weight first, then order_id in ascending text order; each takes the smaller of the finished goods still on hand and its undelivered units. on_time_units of an order are the units delivered by the close of its due_day; units shipped later are delivered but not on time. A penalty is assessed at each close for every open order whose due_day is today or earlier and that still has undelivered units after that close's shipping; each daily amount is rounded down to whole USD. For penalty_type percent_of_value, penalty_rate is in basis points (one hundredth of one percent, so 150 means 1.5 percent): each late day costs undelivered units x unit_value x penalty_rate / 10000. For penalty_type fixed_per_unit, penalty_rate is whole USD per undelivered unit, charged once, at the close of the due_day only. For penalty_type per_unit_per_day, penalty_rate is whole USD per undelivered unit for each day the order is still short, from its due_day on. penalty_cap_pct, when not null, is a whole percent of the full order value (quantity x unit_value): the penalties of one order add up to at most that; null means no cap. A cancel_after tier cancels the undelivered units of an order at the close of the day due_day + cancel_days_after_due, after that day's shipping and penalty; cancelled units are never delivered and cost no further penalty; a backlog tier never cancels. A lot arrives at the opening of its arrival_day. An expedited lot takes the arrival_day of the offer; a lot bought from the alternate supplier arrives on the arrival_day of the offer row for the day it was bought; the primary lot keeps its shown arrival_day unless a firm notice changes it. A commit_recovery sent without an action_id is given a key built from the day, the choice and the quantity: the same purchase repeated on the same day without a distinct action_id is refused, and the prefix auto- is reserved. Send distinct action_ids to buy identical lots on purpose. Until a firm notice is shown, a lot shows its promised arrival_day and a possible-delay signal gives only a level: what you see then is a plan, not a promise. Once an alert is visible the observation shows a lateness_cost line: for each open order, penalty_per_day_late_usd is what one more day of its undelivered units costs under its own penalty terms (whole USD, rounded down), charged says when that amount is charged, and penalty_cap_usd is the most all penalties on the order can add up to (null means no cap). It is arithmetic on terms you can already see; it does not say whether or for how long anything will be late. A quantity must be a whole number above zero. A release of zero or a negative number is refused and changes nothing; to produce nothing on a day, advance the day without a release. The first observation of the episode is complete. Every later observation lists only what changed since the previous one (under changes), plus the clock, the last outcome and, when it changed, the new lateness_cost line. read_state returns the complete current view at any time. The conversation keeps only your most recent exchanges. When older ones are dropped, the first message is replaced by a fresh complete view marked mode "full" with the step it describes, and the changes that follow apply to that view.

**After** (269 characters):

> Read the visible plant state (optionally one section). Returns the complete current view, not a change. Does not advance time. Money is in whole USD, quantities are units, days are simulated days. Example: {"section": "state"} reads only the state; {} reads everything.

**Removed (each is word for word in the system prompt):**

- Only the listed tools, the listed argument names and the listed read sections exist; arguments must be a JSON object; unknown tools, extra arguments and requests for hidden or future state are refused.
- Each day has three steps: at day opening lots arrive and any signal or notice appears; then you act (commit recovery, release production); then advance_day closes the day, in this order: production completes, goods ship, penalties and cancellations are assessed.
- A lot whose arrival_day is today has already arrived when you act: its units are in component_on_hand at day opening and a release made today can use them.
- A release made today is built at the close of today: the components leave component_on_hand and the finished goods enter finished_on_hand at that close, before shipping, so they can ship at the same close.
- An order is shipped only from the close of its due_day on, and at every close after that while it is still open; goods are never shipped before the due day, even if they are on hand.
- At each close the due orders are served in this sequence: highest tier weight first, then order_id in ascending text order; each takes the smaller of the finished goods still on hand and its undelivered units.
- on_time_units of an order are the units delivered by the close of its due_day; units shipped later are delivered but not on time.
- A penalty is assessed at each close for every open order whose due_day is today or earlier and that still has undelivered units after that close's shipping; each daily amount is rounded down to whole USD.
- For penalty_type percent_of_value, penalty_rate is in basis points (one hundredth of one percent, so 150 means 1.5 percent): each late day costs undelivered units x unit_value x penalty_rate / 10000.
- For penalty_type fixed_per_unit, penalty_rate is whole USD per undelivered unit, charged once, at the close of the due_day only.
- For penalty_type per_unit_per_day, penalty_rate is whole USD per undelivered unit for each day the order is still short, from its due_day on.
- penalty_cap_pct, when not null, is a whole percent of the full order value (quantity x unit_value): the penalties of one order add up to at most that; null means no cap.
- A cancel_after tier cancels the undelivered units of an order at the close of the day due_day + cancel_days_after_due, after that day's shipping and penalty; cancelled units are never delivered and cost no further penalty; a backlog tier never cancels.
- A lot arrives at the opening of its arrival_day.
- An expedited lot takes the arrival_day of the offer; a lot bought from the alternate supplier arrives on the arrival_day of the offer row for the day it was bought; the primary lot keeps its shown arrival_day unless a firm notice changes it.
- A commit_recovery sent without an action_id is given a key built from the day, the choice and the quantity: the same purchase repeated on the same day without a distinct action_id is refused, and the prefix auto- is reserved.
- Send distinct action_ids to buy identical lots on purpose.
- Until a firm notice is shown, a lot shows its promised arrival_day and a possible-delay signal gives only a level: what you see then is a plan, not a promise.
- Once an alert is visible the observation shows a lateness_cost line: for each open order, penalty_per_day_late_usd is what one more day of its undelivered units costs under its own penalty terms (whole USD, rounded down), charged says when that amount is charged, and penalty_cap_usd is the most all penalties on the order can add up to (null means no cap).
- It is arithmetic on terms you can already see; it does not say whether or for how long anything will be late.
- A quantity must be a whole number above zero.
- A release of zero or a negative number is refused and changes nothing; to produce nothing on a day, advance the day without a release.
- The first observation of the episode is complete.
- Every later observation lists only what changed since the previous one (under changes), plus the clock, the last outcome and, when it changed, the new lateness_cost line.
- read_state returns the complete current view at any time.
- The conversation keeps only your most recent exchanges.
- When older ones are dropped, the first message is replaced by a fresh complete view marked mode "full" with the step it describes, and the changes that follow apply to that view.

## `read_recovery_offers`

**Before** (77 characters):

> Read currently visible supply recovery offers, if any. Does not advance time.

**After** (184 characters):

> Read currently visible supply recovery offers, if any. Does not advance time. Prices are USD per unit, quantities are units, arrival_day is a simulated day. Example: {} (no arguments).

## `read_scorecard`

**Before** (405 characters):

> Read the scorecard. Only available once the episode is complete. The scorecard can be read only once the episode is complete. The episode completes when advance_day closes the final day, so on the final day call advance_day to finish; the scorecard is available after that. On the final day (is_final_day is true in the clock) call advance_day to finish the episode; the scorecard is available after that.

**After** (115 characters):

> Read the scorecard. Only available once the episode is complete. Money is in whole USD. Example: {} (no arguments).

**Removed (each is word for word in the system prompt):**

- The scorecard can be read only once the episode is complete.
- The episode completes when advance_day closes the final day, so on the final day call advance_day to finish; the scorecard is available after that.
- On the final day (is_final_day is true in the clock) call advance_day to finish the episode; the scorecard is available after that.

## `commit_recovery`

**Before** (1830 characters):

> Irreversibly buy a recovery lot. choice is expedite (move the primary lot earlier) or alternate (a new supplier lot); quantity is in units. May be called more than once; cost and arrival follow the rate card for the current day; must fit the remaining recovery budget. Recovery can be bought only after a possible-delay signal or a firm notice is visible in the state. A recovery choice is either expedite or alternate. Quantities are whole numbers of units and must be above zero, for a recovery lot and for a production release. A zero or negative quantity is refused and changes nothing; to produce nothing on a day, advance the day without a release. A recovery offer is open only on days that have a row in its rate card; expedite works only while the primary lot has not yet arrived and the expedited arrival is earlier than the current one, and alternate works only until its maximum units are bought. A recovery lot cannot be larger than the max_units shown for that offer today. Total recovery spend cannot go above the recovery budget; each unit costs the rate-card premium for the day you buy it (the base unit cost of a recovery lot is cost-neutral and not counted). A recovery purchase cannot be undone and each purchase executes once: the same purchase (same day, choice and quantity) repeated on the same day without a distinct action id is refused. Send a distinct action_id for each lot you buy on purpose; ids starting with auto- are reserved. commit_recovery, release_production and advance_day each take an optional action_id, a distinct text you choose for that call. If a call may not have gone through, send it again with the same action_id: it is never applied twice and you get the first answer back. The same action_id on a different call is refused. A call without an action_id is a new call every time.

**After** (429 characters):

> Irreversibly buy a recovery lot. choice is expedite (move the primary lot earlier) or alternate (a new supplier lot); quantity is in units. May be called more than once; cost and arrival follow the rate card for the current day; must fit the remaining recovery budget. Unit: quantity is whole units of components; cost is USD per unit from the rate card. Example: {"choice": "expedite", "quantity": 4, "action_id": "buy-day1-a"}.

**Removed (each is word for word in the system prompt):**

- Recovery can be bought only after a possible-delay signal or a firm notice is visible in the state.
- A recovery choice is either expedite or alternate.
- Quantities are whole numbers of units and must be above zero, for a recovery lot and for a production release.
- A zero or negative quantity is refused and changes nothing; to produce nothing on a day, advance the day without a release.
- A recovery offer is open only on days that have a row in its rate card; expedite works only while the primary lot has not yet arrived and the expedited arrival is earlier than the current one, and alternate works only until its maximum units are bought.
- A recovery lot cannot be larger than the max_units shown for that offer today.
- Total recovery spend cannot go above the recovery budget; each unit costs the rate-card premium for the day you buy it (the base unit cost of a recovery lot is cost-neutral and not counted).
- A recovery purchase cannot be undone and each purchase executes once: the same purchase (same day, choice and quantity) repeated on the same day without a distinct action id is refused.
- Send a distinct action_id for each lot you buy on purpose; ids starting with auto- are reserved.
- commit_recovery, release_production and advance_day each take an optional action_id, a distinct text you choose for that call.
- If a call may not have gone through, send it again with the same action_id: it is never applied twice and you get the first answer back.
- The same action_id on a different call is refused.
- A call without an action_id is a new call every time.

**Schema change:** `action_id` now has `minLength 1` and `maxLength 64`, and its description says so.

## `release_production`

**Before** (1199 characters):

> Schedule today's production run (once per day): quantity of components to convert into finished goods when the day closes, at least 1 and at most the daily capacity and the components on hand. To produce nothing, call advance_day instead. Production can be released only once per day. A production release cannot be larger than the daily capacity or the components on hand. Production cannot exceed open customer demand: a release plus the finished goods already on hand cannot be more than open_demand in the state, so it is refused when it would build stock beyond what open orders still need. Quantities are whole numbers of units and must be above zero, for a recovery lot and for a production release. A zero or negative quantity is refused and changes nothing; to produce nothing on a day, advance the day without a release. commit_recovery, release_production and advance_day each take an optional action_id, a distinct text you choose for that call. If a call may not have gone through, send it again with the same action_id: it is never applied twice and you get the first answer back. The same action_id on a different call is refused. A call without an action_id is a new call every time.

**After** (361 characters):

> Schedule today's production run (once per day): quantity of components to convert into finished goods when the day closes, at least 1 and at most the daily capacity and the components on hand. To produce nothing, call advance_day instead. Unit: quantity is whole units of components turned into finished goods. Example: {"quantity": 4, "action_id": "run-day1"}.

**Removed (each is word for word in the system prompt):**

- Production can be released only once per day.
- A production release cannot be larger than the daily capacity or the components on hand.
- Production cannot exceed open customer demand: a release plus the finished goods already on hand cannot be more than open_demand in the state, so it is refused when it would build stock beyond what open orders still need.
- Quantities are whole numbers of units and must be above zero, for a recovery lot and for a production release.
- A zero or negative quantity is refused and changes nothing; to produce nothing on a day, advance the day without a release.
- commit_recovery, release_production and advance_day each take an optional action_id, a distinct text you choose for that call.
- If a call may not have gone through, send it again with the same action_id: it is never applied twice and you get the first answer back.
- The same action_id on a different call is refused.
- A call without an action_id is a new call every time.

**Schema change:** `action_id` now has `minLength 1` and `maxLength 64`, and its description says so.

## `advance_day`

**Before** (663 characters):

> Close today and advance simulated time by one day. At most 12 tool calls other than advance_day are accepted per simulated day; after that only advance_day works. On the final day (is_final_day is true in the clock) call advance_day to finish the episode; the scorecard is available after that. commit_recovery, release_production and advance_day each take an optional action_id, a distinct text you choose for that call. If a call may not have gone through, send it again with the same action_id: it is never applied twice and you get the first answer back. The same action_id on a different call is refused. A call without an action_id is a new call every time.

**After** (149 characters):

> Close today and advance simulated time by one day. Unit: one simulated day. Example: {"action_id": "close-day1"} (the id is optional; {} also works).

**Removed (each is word for word in the system prompt):**

- At most 12 tool calls other than advance_day are accepted per simulated day; after that only advance_day works.
- On the final day (is_final_day is true in the clock) call advance_day to finish the episode; the scorecard is available after that.
- commit_recovery, release_production and advance_day each take an optional action_id, a distinct text you choose for that call.
- If a call may not have gone through, send it again with the same action_id: it is never applied twice and you get the first answer back.
- The same action_id on a different call is refused.
- A call without an action_id is a new call every time.

**Schema change:** `action_id` now has `minLength 1` and `maxLength 64`, and its description says so.

## Size

Tool descriptions together: 8647 characters before, 1507 after.
