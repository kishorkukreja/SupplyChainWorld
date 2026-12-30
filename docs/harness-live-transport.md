# Live model transports for the Pi bare check (issue #119 follow-up)

`src/supplychainworld/harness_live_transport.py` is the only code that can send a prompt or a key toward a model host. The model shim
(which holds the keys and enforces free-only OpenRouter, the per-run INR allowance and the INR 10000 total in the committed ledger)
still sits in front of it: every Sarvam call goes shim, then the Sarvam billing guard, then this transport. Nothing here makes a call
in this PR: the tests use loopback stand-ins and a patched name resolver, with a throwaway ledger.

What it guarantees, and what each guarantee is backed by (tests in `tests/test_harness_live_transport.py`):

| Guarantee | Test |
|---|---|
| The live pair cannot be built unless every launch check passes; an unclear or failing answer refuses and opens no socket | `TheLiveBuilderIsGated` |
| The public builder has no gate or check argument; the seams are private and a test fails if anything else calls them | `test_the_public_builder_takes_no_gate...`, `NothingElseOpensAConnection` |
| A transport for another host cannot be made, even with the private token | `test_even_with_the_private_token...` |
| Only the exact provider endpoint, exactly the two headers, a JSON body naming one of the plan's models for that provider; anything else is refused before any lookup | `RequestValidation` (examples and Hypothesis) |
| The owner's go and the committed plan are checked again before every request | `test_taking_away_the_owner_go_stops_the_next_request`, `tests/test_harness_bare_gate.py` |
| No redirect is followed, the response is capped and read under a total deadline, errors carry the exception class only | `StandinTransports` |
| A whole episode runs through real Pi, the shim, this transport and an HTTP stand-in, and the key stays in the shim | `EndToEndThroughTheShim` |

Reviewer findings fixed in this PR: the gate and check could be passed positionally (now private seams); a live transport could be
constructed for another URL with the private token (now refused in the constructor); no total response deadline (a trickle held a
call open for 51 seconds at a 2 second timeout; now cut at the deadline); the go file could arrive with a merge (now must be untracked,
see the plan); the transport accepted any model in the body (now only the plan's models per provider, and only the fields the adapter builds: a body with OpenRouter `models` fallbacks, `route` or `provider` routing is refused, since a free primary could fall back to a paid model).

A second reviewer, on both PRs together, found no way around the go check beyond what is stated here, and no key reaching a log, error, record or Pi's process (Pi gets a per-run token, not the key; its environment is stripped; the guard ledger holds meta only). Its other findings are fixed or stated at the end of `docs/harness-bare-check-plan.md`.

Known limits, stated plainly:
- A module constant cannot be hidden in Python. The private token and seams stop mistakes and are pinned by tests; they do not stop
  code that sets out to bypass them. The real protection is that the live pair needs the owner's go file, which the repository never
  writes and which cannot arrive in a commit.
- The transport is a base transport. Anyone holding one can send any body that names a plan model; the free-only and price guards are
  the shim's, and the transport only repeats the model list as defence in depth. It does not cap parallel calls: the shim does.
- The environment's proxy and CA settings are honoured (the container needs them). The TLS tunnel is still verified end to end.
- A real TLS handshake and a real provider were never exercised. Whether Sarvam accepts Pi's request shape is unknown until the first
  probe, which needs the owner's go.
