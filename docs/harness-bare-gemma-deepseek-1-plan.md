# Pi bare check, Gemma 4 and DeepSeek 1214 (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not authorize the run: that needs the owner's separate go for this plan's hash and the launch checks below. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `a9e9655e1a8a291d2ea51e81619781cd916eadf08ba190eb38a735213e3e9e98` (the hash of `evidence/harness-bare-check/plan_gemma_deepseek_1.json`; the launch check compares them)

## Why

The owner asked (2026-12-31) to test Gemma 4 and the DeepSeek 1214 version on the new harness, after Flint was dropped (its replies were slow) and Intellect 4 stayed rate-limited.

- **DeepSeek 1214** is `deepseekv4.1-flash-1214` on Sarvam. It replaces `deepseekv4.1-flash-1017` in future runs. Sarvam lists the same API, limits and price as 1017; only the checkpoint differs. On OpenRouter it is paid only, so the $0 rule rules that route out.
- **Gemma 4 31B** runs on Sarvam as `gemma4`. The free OpenRouter route (`google/gemma-4-31b-it:free`) was rate-limited throughout November (eval19-3), so the Sarvam route is planned. It costs money; the free route stays the alternative if the owner prefers it, as a separate plan.

## What it is, and what it is not

- 2 Sarvam models, 2 probes and 20 episodes (22 steps), one at a time: Gemma 4 first, then DeepSeek 1214.
- **A first look at two models, not a comparison.** Neither has eval19-5 rows (1214 is a different checkpoint from 1017), so nothing here is compared with the old harness. `decide` reports `not_compared`, integrity (feasible, replay, leaks, non-positive quantities) is judged on every row, and the verdict is `incomplete` by construction. The first run's verdict stays `incomplete`; the 24-cell rule is not lowered.
- Each model is probed first. A model whose probe fails is excluded with no substitute.

## What it costs (an ESTIMATE, PROVISIONAL)

| model | price per 1M tokens (input / output, excluding GST) | probe | 10 episodes | 
|---|---|---|---|
| gemma4 | ₹35 / ₹90 | about ₹4 | about ₹64 |
| deepseekv4.1-flash-1214 | ₹14 / ₹55 | about ₹2 | about ₹26 |

About **₹96 in all** (GST 18 percent is included), against the ₹10,000 total across all runs (₹9,746.66 left when the plan was made). How it was worked out: the request sizes of a real Pi episode (the committed dry run) priced at Sarvam's prices, with call and completion-token counts borrowed from other models (DeepSeek 1017 for 1214; the pooled Sarvam models for Gemma 4, which has none of its own). Gemma 4 does not reason unless asked, so its real completion counts may be lower; DeepSeek 1214 reasons by default, so they may be higher. For comparison the first run's estimate was ₹76 and it cost ₹86.30.

Limits that stay: one Sarvam episode never spends more than the per-episode cap, and the run pauses after the first Sarvam model (Gemma 4) if it costs more than 1.5 times its estimate; resuming then is the owner's decision.

## The per-episode cap of INR 10 and Gemma 4

*Update 2026-12-31: this limit was removed by the owner after Gemma 4's probe hit it (run `2a117dd1ddcb`: Gemma 4 not tested). The text below is what the plan said before the run and is kept as it was.*

One Sarvam episode may never spend more than INR 10, and a call is refused when its worst-case price (the prompt plus the full 8192-token reply, GST included) would pass what is left of that INR 10. For Gemma 4 that worst case is about INR 2.5 to 2.8 per call, and the plan's own estimate for a 10-day episode is INR 6.5 to 7.6. So a long Gemma 4 episode, or one with long replies, can reach the cap near its end: the call is refused ("not sent", HTTP 402), the episode stops early, and two such episodes in a row set the model aside (`provider_breaker`). The first run's models cost at most about INR 2.6 per episode, so this has not happened before. This is a loss of data, not an overspend. DeepSeek 1214 peaks at about INR 3.8, so it is not at risk. The cap is left at INR 10 because it is the limit the owner approved; raising it (for example to INR 15) is the owner's decision and changes the plan hash.

## The output cap

Both DeepSeek checkpoints reason by default and their reasoning tokens count toward `max_tokens`; if the budget runs out mid-thought the reply ends with `finish_reason: "length"` and empty content. In the first run two 1017 episodes ended that way at the 8192-token cap. The harness sends 8192 for every model, as before, so 1214 can end the same way; this is reported, not tuned. Sarvam's docs give no per-model output limit for 1214 or Gemma 4 beyond the context window (1,048,576 and 262,144 tokens). Raising the cap or lowering the reasoning effort would change what is measured and the price, so it is not done here.

## What must be true at launch

1. The price table in `sarvam_adapter_v2.py` (a new version beside the frozen `sarvam_adapter.py`, which is not edited) is re-read against Sarvam's pricing page and confirmed; the plan binds its hash.
2. The committed ledger opens and equals origin/main; no other run holds it; one run at a time; `SARVAM_API_KEY` is set (by name).
3. The run is started with `SCW_BARE_PLAN=plan_gemma_deepseek_1.json`; the go names this plan's hash, so no other plan's go can start it. No OpenRouter model is in the plan.
4. Sarvam's introductory prices for DeepSeek 1214 end with 2026. A run that starts or runs in 2027 must re-read the prices first.

## Not done here

- No go has been given and none is assumed.
- Whether Pi bare behaves with these two models is unknown; the probes are how this is found out.
