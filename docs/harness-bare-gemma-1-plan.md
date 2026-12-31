# Pi bare check, Gemma 4 alone (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not authorize the run: that needs the launch checks below to pass (the owner gave a standing yes for test runs on 2026-12-31, with the INR 10,000 total as the only hard stop, and a yes to Gemma 4 on 2026-12-31 06:00). All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `6e6e9e4099239b2d5754ec52f8207e853c29492badaed71db0fd6a269a95d74c` (the hash of `evidence/harness-bare-check/plan_gemma_1.json`; the launch check compares them)

## Why

Run `2a117dd1ddcb` (plan `4c0df0ce…e154`) did not test Gemma 4. Its probe, a 5-day episode, spent INR 7.97 in 21 requests and was then stopped because the next call could have passed the INR 10 limit of one episode. The owner removed that limit (2026-12-31) and said yes to Gemma 4 after the manager test. DeepSeek 1214 finished in that run and is not repeated. Gemma 4 runs on Sarvam as `gemma4` (the free OpenRouter route was rate-limited in November).

## What it is, and what it is not

- 1 Sarvam model, 1 probe and 10 episodes (11 steps).
- **A first look at one model, not a comparison.** Gemma 4 has no eval19-5 rows, so nothing is compared with the old harness. `decide` reports `not_compared`, integrity is judged on every row, and the verdict is `incomplete` by construction.
- The probe comes first. If it fails, Gemma 4 is excluded and nothing is substituted.
- No per-episode money limit. What stays: the INR 10,000 total, the per-call worst-case reservation, the request count per episode, and the pause at 1.5 times the estimate.

## What it costs (an ESTIMATE, PROVISIONAL)

The plan's own figure is in `expected_sarvam_inr`. It is the borrowed-counts estimate (request sizes of a real Pi episode priced at Sarvam's prices, call and token counts borrowed from other Sarvam models) scaled by one measurement: the Gemma probe in run `2a117dd1ddcb` cost INR 7.97, a lower bound, against a borrowed-counts estimate of about INR 4.3. A 10-day Gemma episode may cost INR 10 to 25, so the full set is roughly INR 85 to 250. The estimate is not a measurement of the full set; the run pauses and reports if it costs over 1.5 times the figure, and resuming then is the owner's decision.

## What must be true at launch

1. Sarvam's pricing page re-read and the price table in `sarvam_adapter_v2.py` confirmed (gemma4 INR 35 input, 10 cached, 90 output per 1M, excluding GST). The plan binds the table's hash.
2. The committed ledger opens and equals origin/main; no other run holds it; one run at a time; `SARVAM_API_KEY` is set (by name only).
3. The run is started with `SCW_BARE_PLAN=plan_gemma_1.json`; the go names this plan's hash.
4. No other run is on: a run by another thread pushes to main after each episode.

## Not done here

- No go file has been written and no model has been called.
- Whether Gemma 4's full 10-day episodes complete within Pi's 300-second limit is unknown; the probe and rows will show it.
