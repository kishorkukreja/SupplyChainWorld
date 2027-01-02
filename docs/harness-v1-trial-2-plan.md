# v1 trial2 plan (plan_v1_trial_2.json)

plan_sha256: `5439a7640e0d829861d2d5a9208619d3c47eb54a08c9a9fa2187e7a8cde128ba`

PLAN, not a run. Merging it starts nothing; a run needs the owner's go for this exact hash. owner review only, not independent practitioner review; every business number and threshold is PROVISIONAL, needs practitioner value

## What it measures
Measure the cost, requests and input size of each arm (descriptive only, no verdict). No claim about model ability or training value.

## Arms (the same limits for every arm)
- basic: basic Pi harness (profile `pi_bare_v9`)
- onestep: one-move-only (the lock, nothing else) (profile `onestep_v9`)
- full: full v1 (plan, preview, skills, sums, adviser) (profile `full_v5_v9`)

```json
{
 "model_requests_per_episode": {
  "s09-warned-delayed-10d": 60,
  "s09-alt-cheaper-winnable-10d": 60
 },
 "reply_limit_tokens": 16384,
 "stop_at_game_end": true,
 "logs_saved": true,
 "episode_timeout_s": 1200,
 "adviser": "a separate role on the Sarvam route, at most 3 requests, its own shim room (full arm only), counted and priced"
}
```

## Queue (4 steps)
- probe glm5.3-flash basic s09-warned-delayed-10d repeat 0
- episode glm5.3-flash onestep s09-warned-delayed-10d repeat 1
- episode glm5.3-flash full s09-warned-delayed-10d repeat 1
- episode glm5.3-flash full s09-alt-cheaper-winnable-10d repeat 1

## Spend (PROVISIONAL)
Expected Sarvam INR 30.70 (range [18.42, 61.4]). PROVISIONAL guesses per episode (GUESS_INR); the trial replaces them with measured rupees, requests and input size per arm
the run stops and reports when its own spend reaches run_stop_inr (INR 60)
Project total: INR 10000 across all runs (committed ledger); allowance INR 8996.03 was what was left when the plan was made.

## Reported (descriptive only, no verdict)
```json
{
 "descriptive_only": true,
 "reported_per_arm": [
  "episodes",
  "completed",
  "requests",
  "input_chars",
  "output_tokens",
  "inr",
  "advisor_asked",
  "advisor_answered",
  "advisor_inr",
  "otif_orders_met",
  "units_on_time_share",
  "net_cost",
  "stop_reasons"
 ]
}
```
