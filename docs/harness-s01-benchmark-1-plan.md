# S01 final benchmark: plain Pi against the full harness (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not start the run: that needs the owner's go file for this plan's hash and the launch checks. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `daf12d167143dd5f577c752f4afd7344c80984e8d915150d3e27cdd0a50bf125` (the hash of `evidence/harness-bare-check/plan_s01_benchmark_1.json`; the launch check compares them)

## Question

Across all models together, does the full harness meet more orders on time and in full (OTIF) than plain Pi, on the finished supplier-delay scenario (S01 v0.9 supplier delay)? No claim about model ability or training value.

## What runs

- Nemotron 3 Ultra (OpenRouter free route) (openrouter)
- Qwen4 35B-A3B (NVIDIA trial route, results internal only) (nvidia)
- GLM 5.3 flash (sarvam)
- Sarvam 105B (sarvam)
- DeepSeek V4.1 flash 1214 (sarvam)
- Gemma 4 31B (sarvam)

Each model runs every one of the 5 cases 3 times with plain Pi and with the full harness, paired cell by cell, one episode at a time. Each model first runs one short check (plain Pi, one case) that its tool calling works; a model that fails it is set aside and reported as not tested, and contributes nothing to the pooled result. An episode that ran but was not scored (it timed out, did not finish, or the harness lost it) counts as zero orders met for its profile; an episode lost to the provider's outage or rate limit drops its cell; both are counted and shown, and the same estimate on scored episodes only is shown beside it. The order of the two profiles in a cell alternates by repeat. Every episode has the same 1200 s limit, for every model and both profiles. 186 steps in all.

## How the answer is read

The main result is pooled over the models: the mean of each model's mean paired difference in OTIF orders met, with a 95 percent bootstrap interval (fixed seed). Per-model differences are shown, not declared: with 3 repeats they only show large effects. The smallest difference worth acting on is 0.20 orders per episode (20 more per 100 runs; the owner's choice, 2026-12-31). If fewer than 4 models have 10 paired cells, or over 20 percent of cells in a profile are unscored, the result is inconclusive.

## Extension

After repeat 3 the run decides once whether the spread of the paired differences (never their direction) says 5 repeats cannot see that difference. If so, it pauses and waits for the owner's own yes, given by resuming the run (never on the first launch); the owner can also decline and finish on 3 repeats. The extension adds repeats 4 and 5 for every model and both profiles.

## Money

Expected Sarvam spend about INR 1373 (range 1059 to 1874), including the advisor for every model; the extension, only if the owner says yes, adds about INR 902 (range 694 to 1236). PROVISIONAL. Prices: sarvam-105b and deepseekv4.1-flash-1214 have introductory prices that end with 2026 and no 2027 price is published; as the owner decided on 2026-12-31 (start, budget for double prices) both are counted at EXACTLY DOUBLE their pinned price, in this estimate and in the run's ledger, from the ASSUMED table in this plan (not a published price; a published price replaces it and the plan is rebuilt). No limit of the run's own: the run is bounded by the INR 10000 total across all runs in the committed ledger, and it pauses if the first Sarvam model costs over 1.5 times its estimate. OpenRouter models are free only. NVIDIA is a trial route: internal use only, no sealed data sent, results from it are not distributed.

## What it cannot show

Software and stand-in rehearsals say nothing about model ability. A rehearsal cannot show a real provider, real prices, TLS, a real GitHub remote or a container that disappears without a signal.
