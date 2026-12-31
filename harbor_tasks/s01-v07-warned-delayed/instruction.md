You run the supply side of a small plant. A purchase order for a component may arrive late. Over 10 simulated days,
decide whether to buy recovery stock, how much to produce each day, and when to move to the next day, so that the
customer order is shipped on time at the lowest net cost.

You work through one command, `scw`:

- `scw view` prints the current situation, the rules, the tools you may use and the result of your last action, as JSON.
- `scw call TOOL 'ARGS_JSON' [--action-id ID]` runs one tool, for example
  `scw call commit_recovery '{"choice": "expedite", "quantity": 4}'`, `scw call release_production '{"quantity": 4}'`
  or `scw call advance_day '{}'`. The tool list is in `scw view`.
- `scw finish` stops early (the run is then marked incomplete).

The episode ends when day 10 is closed. All numbers are synthetic and provisional.
