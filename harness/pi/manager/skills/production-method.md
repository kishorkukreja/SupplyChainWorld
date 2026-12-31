---
name: production-method
use_when: You are deciding how much to release into production today.
---
One release is allowed per day. It cannot be larger than the daily capacity, the components on hand, or the open demand less the finished goods already on hand.

Goods ship only from an order's due day on, never before, so building early is useful only to have goods ready at the due day. A release made today is built at today's close and can ship at that same close if the order is due.

Method: take the smallest of capacity, components on hand, and open demand less finished goods. Release that amount unless you are deliberately holding components for a later day. Components left at the end earn a salvage credit, but goods delivered avoid penalties.
