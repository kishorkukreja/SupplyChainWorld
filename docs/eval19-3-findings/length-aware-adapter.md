# Length-aware adapter (finding G1): what was built and what blocks the rest

Date: 2026-11-28. Software only, no model call. Code: `src/supplychainworld/llm_adapter_v2.py`. Tests: `tests/test_llm_adapter_v2.py`. Needs a decision by Kish before any live use, because it is an adapter that makes model calls. All business numbers are PROVISIONAL, needs practitioner value. Nothing here is a claim about model ability.

## Built (no frozen file edited)

- A cut reply is one with finish_reason `length`, no tool call and empty text. Only that exact pattern counts. A reply with text and no tool call is still `no_tool_call`.
- The nudge for a cut reply says it was cut off because it ran out of output space and asks for a short single tool call.
- The retry sends a larger `max_tokens`: base times growth per consecutive cut (default 2), never above the ceiling (default 8192, hard limit 16384, checked at construction).
- Cut replies have their own nudge budget (default 2), separate from the prose nudge budget (`max_nudges`). One decision costs at most 1 + both budgets model calls, and `max_model_calls` still applies. A tool call resets the cut count and the cap goes back to the base.
- When the cut budget runs out the stop reason is `truncated`, with failure class `truncated`. The runner records the episode as `agent_stopped`.
- Spend: the raised cap is the request's own `max_tokens`. `SarvamTransport` reserves its worst case from that field before the request leaves, so the raised cap is reserved at the raised price, and a call that does not fit the INR cap is refused and never sent (tested). OpenRouter ids are still refused unless `:free` (the frozen config refuses them first, and the new agent re-checks a config that was changed after construction).
- `eval19_v3_summary_v2` now also counts `truncated_stops`.

## What blocks the rest (not forced)

1. `scripts/run_eval19_v3.py`, `eval19_v3_run.py`, `eval19_v3.py`, `sarvam_adapter.py` and `llm_adapter.py` are hashed in `evidence/eval19-3/plan.json`, and the committed plan must stay valid. The run orchestration calls `eval19_v3.run_s01_episode` and `sarvam_adapter.run_s01_episode`, which build the frozen agent. Using the new agent in a real run therefore needs a new run script and a new plan (an `eval19-4` plan with its own hashes), committed before any call. That is a new pre-registration, so it is the owner's decision. `llm_adapter_v2.run_s01_episode` is the entry point such a script would call.
2. `max_output_tokens` and the nudge budget are fixed in the frozen plan (4096, 2). The new plan would have to state the ceiling and the nudge budgets. The worst-case request count in a plan must then use 1 + length budget + prose budget per decision.
3. The Sarvam INR cap statement ("committed test plan before any call") must be restated in that new plan with the higher worst-case reservation per call. A raised cap raises each call's reservation, so fewer calls fit under the cap near the end of a run. That is the safe direction, but the plan should say so.
4. Whether a larger cap fixes the 4096-token cuts on these models is unknown. The stress test shows cuts at exactly 4096 completion tokens with empty text. If a model spends its whole budget on hidden reasoning, a larger cap may be cut too, and the result is a `truncated` stop. This was not tested with any model.
