# S01 small test: plain Pi against the plan-first full harness (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not start the run: that needs the owner's go file for this plan's hash and the launch checks. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `c22680a5436d6f59f8b58ff8b5910f39f2423a8ffa748d8026ecf2feb342a033` (the hash of `evidence/harness-bare-check/plan_s01_small_1.json`; the launch check compares them)

## Question

Does the plan-first full harness (`full_v4_v9`, arm label `full_v3` in the records) act during the game, and is it not much worse than plain Pi (`pi_bare_v9`)? This is a small test (issue #174), not the benchmark: two models are fewer than the benchmark's 4, so its pooled verdict is "inconclusive" by construction. It shows mechanics and large losses only. No claim about model ability or training value.

## What runs

Models:
- Nemotron 3 Ultra (OpenRouter free route) (openrouter)
- GLM 5.3 flash (sarvam)

Cases (s09-alt-cheaper-10d is left out: on-time-in-full cannot be reached there (best 8 of 12 units of order O1 by day 3 over 1,125 action sequences)):
- s09-sudden-5d (5 days)
- s09-warned-delayed-10d (10 days)
- s09-warned-no-delay-10d (10 days)
- s09-multitier-cancel-10d (10 days)

Each model first runs one short check (plain Pi, s09-sudden-5d), then every case 2 times with plain Pi and with the full harness, paired cell by cell, one episode at a time, route Harbor only. 32 episodes and 2 checks in all. One limit of 1200 seconds an episode for both arms. The advisor (glm5.3 on Sarvam, at most 3 calls an episode) is available to both models in the full arm.

## Extension

None. This test never grows.

## Money

Expected Sarvam spend about INR 113 (range 90 to 135), including the advisor for both models; the full arm is counted at 2.3 times plain Pi (measured on glm5.3-flash, not the benchmark's 1.5). The owner's stated ceiling for this test is about INR 250; the run has no money limit of its own to enforce it (the owner removed run and episode limits). It pauses after the first Sarvam model if that model cost over 1.5 times its estimate, and the INR 10000 total across all runs stays the only hard stop. OpenRouter is the free route at USD 0. PROVISIONAL.

## What would justify a bigger run

The conditions that would justify a bigger run, fixed before any result: (1) in at least 90 percent of full-arm episodes the plan is written on day 1; (2) the manager asks at least one decision in every full-arm episode and at least one advisor call is made across the full-arm episodes; (3) no reply of either arm is cut at the reply ceiling; (4) the full arm is not worse than plain Pi by more than 0.25 orders met in the mean over the paired cells of each model. Two models are fewer than the benchmark's four, so the pooled verdict is "inconclusive" by construction: this test shows mechanics and large losses only.

## What it cannot show

Software and stand-in rehearsals say nothing about model ability. Whether real models keep to one decision at a time is what this test looks at; two models and 2 repeats are too few to rank the two arms.
