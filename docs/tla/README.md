# TLA+ model of the v1 manager loop

`ManagerLoop.tla` (with `ManagerLoop.cfg`) models the manager's turn loop from `docs/harness-next-version-spec.md` sections 4.2 to 4.4 and 4.7: one world change at most per turn, a logged intent before every world call, three bad proposals end the turns of a day, the fallback closes a day with `end_day` only, the adviser is capped, a day ends only once it is closed, a failed log write stops play, and every episode ends.

What a model answers is a free choice in the model, so TLC checks every possible model behaviour. The bounds are small (4 days, 4 turns a day, 3 bad proposals, 3 adviser calls). The code's limits are larger and PROVISIONAL.

Run it: download `tla2tools.jar` (TLA+ tools v1.8.0 from github.com/tlaplus/tlaplus/releases), then

    java -cp tla2tools.jar tlc2.TLC -config docs/tla/ManagerLoop.cfg -deadlock docs/tla/ManagerLoop.tla

`tests/test_v1_tla.py` runs it, and also runs six deliberately broken copies (no write-ahead, two plays in a turn, no bad-proposal limit, unbounded adviser, a failed log write treated as written, a day that advances unclosed) and requires TLC to catch every one. Set `SCW_TLA2TOOLS` to the jar; without Java and the jar the tests skip (`SCW_REQUIRE_TLA=1` makes them fail instead).

`tests/test_v1_tla_conformance.py` reads real live logs, with nothing imported from the loop, and checks the same rules. The model shows the rules hold for any behaviour; the conformance test is the link to the Python code. It is a check on logs of runs, not a proof about the code.
