# Refusal text coverage on S01 v0.6 (finding G7)

Date: 2026-11-28. Findings only. v0.6 (world, runner, prompt) is not edited. Tests: `tests/test_refusal_text_v6.py`. No model was called: a mocked model sent scripted bad actions through the real adapter path, the v0.6 runner and world, the independent checker, replay and the leak scan. A property test also sent arbitrary quantities through the tool interface. All business numbers are PROVISIONAL, needs practitioner value. Owner review only. Nothing here says anything about model ability.

## What was triggered

| Refusal | Exact reason text the model receives | Triggered by (fixture) | Rule it maps to |
|---|---|---|---|
| Budget | `recovery budget exceeded` | expedite 8 units (spend 32 of 40), then alternate 3 more (warned-delayed) | `budget` |
| Window (lot already moved) | `recovery offer window not open, closed or exhausted today` | expedite 8, then expedite 1 more (warned-delayed) | `offer_window` |
| Window (no rate-card row today) | same text | alternate 1 unit on day 4, after the card ended (warned-delayed) | `offer_window` |
| Units | `quantity exceeds units available for this recovery` | expedite 9 when max_units is 8 (warned-delayed) | `offer_units` |
| Demand cap | `production exceeds open customer demand` | release 4 on the last day after buying 3 alternate units and releasing 0, 1, 4, 4 (sudden-5d) | `demand_cap` |

For all five: the reason is present in the tool result, maps to a stated rule, the sentence of that rule is in the system prompt and in the tool description, the call changes no state and still counts as a call, the reason holds no digit, outcome word, scenario id or hidden parameter name, and the leak scan finds nothing. After each bad action the episode still completes, verifies and replays.

## Which texts are clear and which are not

Clear enough (a model that read the rules can act on them):
- **Budget.** Names the constraint. The number needed to correct the call (`budget_remaining`) is in the same observation. It does not say how much the refused lot would have cost, so the model must multiply the shown premium by its quantity.
- **Units.** Names the constraint. The limit (`max_units` per offer today) is in the same observation. It does not say which limit was passed, expedite lot size or alternate units left.
- **Demand cap.** Names the constraint. `open_demand` and `finished_on_hand` are in the state, and the rule sentence says release plus finished goods cannot pass open demand. The reason text alone does not give the room left (`open_demand` minus `finished_on_hand`).

Not clear:
- **Window.** One text covers at least five different causes: today has no row in the rate card (too early or too late), the primary lot already arrived, the primary lot is already expedited, the expedited arrival would not be earlier than the current one, or the alternate units are all bought. The model cannot tell which from the reason. The rule sentence lists the causes, but the refusal does not pick one. This is the weakest of the four. A repeated expedite after a full-lot expedite (the first window script) is a likely model mistake and gets no hint that the lot is already moved.

Other lumped texts seen while reading the source, not exercised here: `capacity or available material exceeded` (two causes in one text), `duplicate commitment: commit_id already executed or invalid` (two causes).

## Suggestions (not built, they change the world or runner text, so they need the owner)

1. Split the window text by cause, and say which. Example shape: `expedite is closed: the primary lot is already moved earlier` or `no alternate rate-card row on day 4`.
2. Add the visible limit to the budget, units and demand refusals (remaining budget, units left, room under open demand). These are all already visible to the agent, so no hidden state would be added; a no-leak test must still be kept for the new text.
3. Split the capacity and material text.

Until then, v0.6 refusals are safe (no leak, no state change) but the window refusal in particular gives a model little to correct from.
