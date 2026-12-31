# Advisor: advice from a stronger model for a stuck agent

Issue #60, design doc 5.20. Built, off in `pi_bare` and `full_v1(_v9)`, on in the profile `full_v2_v9` (mode `on_request`, decided 2026-12-31) and, as a named variant, `full_v2_stuck_v9` (mode `on_request_or_stuck`).

**What it does.** One extra tool, `ask_advisor()`, with no argument. The world server sends the advisor model the state the agent already sees (without `last_outcome`, which can echo the agent's words), the world's own fixed rule sentence for each recent refused action, and a fixed question, and returns the advisor's text, marked as advice. **Nothing the asking model wrote leaves**: no question, no arguments, no refusal text that could echo them. This treats all six benchmark models the same and keeps NVIDIA-route model text (trial terms bar distributing outputs) away from Sarvam. The agent decides; every action still goes through the world's own rules. The call never reaches the world: no state change, no day, nothing in the world's journal or transcript. Its own record is `advice.jsonl` in the run directory.

**Rules (all tested).**
- Modes: `off`, `on_request` (any time inside the caps), `on_request_or_stuck` (answers only while stuck).
- Stuck means: two refused actions today (refused by the world or blocked by the precheck), or the same refused action twice.
- Caps: 1 answer per day, 3 per episode, advice up to 1500, at most 6 refusal lines of 200 characters, 500 output tokens, state up to 24000 characters. Over a cap: refused, costs nothing, changes nothing. An unreachable advisor: refused, not counted, never retried.
- What leaves: the request is scanned for hidden keys, private markers and the fixture name; a request that fails is not sent. A test plants a marker in refused calls and checks it never reaches the advisor or `advice.jsonl`.
- The advice is text. Instructions inside it cannot add a tool, change a limit or act.
- The advisor model is a setting (`harness_advisor.DEFAULT_MODEL = glm5.3`, a profile field and part of the configuration hash). Changing it changes the hash.

**Cost (PROVISIONAL, needs practitioner value).** glm5.3 on Sarvam is INR 126 in and 390 out per million tokens before 18 percent GST (docs.sarvam.ai pricing, read 2026-12-31). One call of about 2000 tokens in and 300 out is about INR 1.4, so at most about INR 4 to 7 more per Sarvam episode, inside the existing INR 10000 total. A call by a free-model episode also spends Sarvam money: the advisor is paid whichever model asks.

**What is NOT built (decision for Kish).** The live route. The advisor posts to the host's model shim with the shim's URL and token. For a paid call to glm5.3 the shim's plan must list the model and its transport must price it, and the pinned price table (`sarvam_adapter.PRICES_INR_PER_M`, bound by every plan) has no glm5.3 row. That belongs in a separate price table, added where the final benchmark plan is built, so this change does not touch the pinned table, the shim or the ledger. Until then `full_v2_v9` can run only against a stand-in advisor, and no run is planned with it.

**How often 'stuck' would fire (measured on committed records, 2026-12-31).** On the 60 eval19-5 episodes (old harness, v0.7) the rule would have fired in 2 (3 percent): 52 episodes had no refused action, 6 had one, 2 had two. On the 90 Pi bare episodes only the count of invalid actions is recorded (82 with 0, 7 with 1, 1 with 2), so it would have fired in at most 1 (about 1 percent). So `on_request_or_stuck` is expected to be used rarely; `on_request` lets the model ask whenever it chooses. The coordinator chose `on_request` for the benchmark profile `full_v2_v9`, with the caps unchanged; `full_v2_stuck_v9` keeps the stuck-only rule.
