---
name: delay-handling
use_when: A supplier signal or notice is visible, or you must judge whether a lot will arrive in time.
---
A possible-delay signal gives only a level. It is a warning, not a promise, so treat the arrival day shown as a plan. A firm notice gives a revised arrival day and is the one to act on.

Method:
- Take the arrival day of each lot that has not arrived. If a firm notice names a revised day, use that day.
- Work out how many units can be built by each order's due day. A lot is usable on its arrival day, and production released that day completes at that day's close.
- Compare the units you can build with the quantity each order needs. The difference is the shortfall to cover or to accept.
- Read the lateness_cost line when it is shown. It is what one more late day costs under each open order's own terms, and it is arithmetic on terms you can already see.

A signal can fade and a notice can be revised, so look again whenever something new appears.
