# Sarvam price table re-read, 2026-12-31 (issue #96)

Source: the Sarvam pricing page (https://docs.sarvam.ai/api-reference-docs/getting-started/pricing), read 2026-12-31 through a page fetch.
All numbers are INR per million tokens, excluding GST. Owner review only; PROVISIONAL.

| Model | Input | Output | In `PRICES_INR_PER_M` (`sarvam_adapter_v2.py`) | Match |
|---|---|---|---|---|
| sarvam-105b | 10 | 25 | (10.0, 25.0) | yes |
| glm5.3-flash | 13.5 | 45 | (13.5, 45.0) | yes |
| deepseekv4.1-flash-1017 (standard) | 14 | 55 | (14.0, 55.0) | yes |
| deepseekv4.1-flash-1214 | 14 | 55 | (14.0, 55.0) | yes |
| gemma4 (Gemma 4 31B) | 35 | 90 | (35.0, 90.0) | yes |

- The page also lists a separate "deepseekv4.1-flash-1017 Interactive" variant at 25 / 105. We do not use it.
- Reasoning tokens: the page says they are billed as output tokens. The adapter prices `completion_tokens` as output and adds GST (`GST_FACTOR`), so the pricing basis agrees. Whether the API's `completion_tokens` field already includes reasoning tokens was not checked against a real response and is still open; if it does not, the ledger would under-count. A check needs one paid call or a recorded response with a reasoning model, so it waits for the benchmark's first recorded responses.
- Introductory prices: the page says they apply to sarvam-105b, deepseekv4.1-flash-1017 (standard) and deepseekv4.1-flash-1214, and gives an end date ("through the end of 2026") only for 1214. Project notes said all of them end with 2026; the page does not say that for the others. Re-read before any run in 2027.
- Result: the table used for the eval19-5 spend (about INR 70) and the Pi bare runs matches the page today. No code change.
