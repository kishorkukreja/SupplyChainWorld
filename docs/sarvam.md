# Sarvam provider for the S01 run (adapter version 2)

Status: code and mocked tests only. No call has been made to Sarvam. `SARVAM_API_KEY` is read from the environment only.

## Decision this implements

Owner decision 2026-11-23: Sarvam gets its own adapter (cap first set at INR 1000, then raised to INR 10000 the same day). The $0 free-only rule stays for OpenRouter. Sarvam calls are paid, with one
hard cap of INR 10000 across all Sarvam models in a run. **Changed 2026-12-29 (owner decision, see the section at the end): the INR 10000 is in total across all runs, not per run.** `llm_adapter.py` is not edited (the first diagnostic's manifest hashes it),
and it still refuses every non-free OpenRouter id (a test checks this).

**Wording now applied in CLAUDE.md (owner decision 2026-11-23); previously proposed text:** replace "No paid model calls. Free-tier models only, with a $0
ceiling, through the existing adapter." with "OpenRouter: free-tier models only, $0 ceiling, through `llm_adapter`. Sarvam: paid,
through `sarvam_adapter` only, with a hard cap of INR 10000 in total across all runs (changed 2026-12-29), stated in the committed test plan before any call."

## How it works

- `SarvamConfig`: an `AdapterConfig` that accepts only models in a pinned price table: `sarvam-105b`, `glm5.3-flash`,
  `deepseekv4.1-flash-1017`. The cap must be above 0 and at most INR 10000.
- `SarvamTransport`: a base transport. Wrap it in `eval19.Guard` like the OpenRouter one, so request caps, throttle, leak scan and
  ledger are unchanged. It drops `parallel_tool_calls`, refuses any call whose worst-case price could pass the cap, prices each answer
  from reported tokens, writes the estimate into `usage.cost` so the agent's own budget check works, and stops for good on HTTP 402.
- `SarvamSpend`: the running total in INR, rebuilt from a ledger file so a restart cannot exceed the cap.
- `run_s01_episode`: the S01 v0.6 episode on a Sarvam model; grade it with `eval19_v3.grade_s01`. The manifest says provider sarvam,
  paid and capped, not free-only.

## Money rules

- Costs are ESTIMATES from a pinned table, PROVISIONAL: read from docs.sarvam.ai on 2026-11-23, listed without GST, so GST (18 percent)
  is added, and cached-input discounts are ignored. Re-read the pricing page before the run and update the table in a new commit.
- Worst case before every call: one token per request byte plus the full `max_tokens` output. Each call RESERVES its worst case
  atomically (so concurrent calls cannot both pass) and the reservation is written to the ledger before the request is sent. It is
  settled at the priced usage afterwards. A reservation that never settles (a crash or kill) stays counted at its worst case after a
  restart.
- Charged at the worst case, never at zero: missing or junk usage, a timeout, a 5xx, an unreadable 200. Not charged: an HTTP 4xx
  refusal (the provider rejected the request). Every retry is a new reservation.
- If a provider ever reports more tokens than the request allowed, that call is counted, every later call is refused, and the ledger
  records `provider_exceeded_limits`. The cap is exact only for a provider that respects `max_tokens`.

## Not yet checked (needs a live call, in a session that has the key)

- That Sarvam accepts the request shape (tools, `tool_choice`) and returns `usage` with prompt and completion tokens.
- Whether reasoning tokens appear in `completion_tokens` (the docs say they are billed as output).
- Sarvam's terms on training use of requests and outputs: not found in the docs read. Check before any teacher or training use.

## The total across all runs (owner decision 2026-12-29, issue #107)

INR 10000 is in total across all runs, including the spend already recorded. The wording above that said "per run" is superseded.

- One committed ledger, `config/sarvam_total_ledger.jsonl`, in the same record format `SarvamSpend` reads. Code: `harness_sarvam_total.py`. The model shim opens it for every Sarvam plan and for nothing else. A missing, unreadable, damaged or different ledger refuses the plan; it is never read as zero (a fresh container has the file because it is committed).
- Starting balance INR 160.43: eval19-5 as recorded in `evidence/eval19-5/results/sarvam_spend.jsonl` (INR 70.43, 436 calls) plus eval19-3, whose ledger is not in the repository, entered as an ESTIMATE of INR 90 (the notes say about INR 86, rounded up). The estimate is PROVISIONAL and should be replaced if the real ledger is found. Any earlier Sarvam use with no record is not counted (a known gap).
- Each run states an allowance in its plan. The run's cap is the smaller of INR 10000 and (spend so far + allowance), so no run, restart or later run can take the total past INR 10000.
- New spend is appended to the ledger as calls are made. It is durable only once the file is committed and pushed after the run. The shim does `git fetch origin main` and `check_remote` itself on every start (on by default; in production it cannot be turned off or aimed at another ref, and it reads `refs/remotes/origin/main`, so a local tag cannot shadow it): it refuses to start if origin/main holds spend this copy lacks, if the two have diverged, or if git or the remote cannot be read. Nothing enforces that the ledger is committed and pushed after a run beyond the next run's check, so push it right away.
- Every record is validated on open (known kind, finite non-negative numbers, unique reservation ids, settlements naming an open reservation). A NaN, negative or repeated record refuses the plan. A torn last line (a crash mid-write) also refuses and needs a manual fix. A stop event written because an earlier run used up its own allowance (`cap_reached`) does not stop the next run; `credits_exhausted` and `provider_exceeded_limits` do, until Kish clears them.
- Not fully preventable in software: two sessions or branches that both start before either pushes can each spend the same remaining balance. The rules are one real run at a time, on Kish's go, with the previous run's ledger pushed first. The lock only stops two processes on one copy.
- The old run scripts (`run_eval19_v3.py`, `run_eval19_v5.py`, `run_eval19_v3_model.py` and the modules behind them) are frozen and keep their own per-run ledgers. They cannot be stopped without editing them. They must not be used for Sarvam; a test pins that no new module names the spend classes outside the shim and the ledger module.
