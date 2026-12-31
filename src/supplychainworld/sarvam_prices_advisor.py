"""The advisor's own Sarvam price table (S01 full harness, issue #60). A separate table on purpose.

`sarvam_adapter_v2.PRICES_INR_PER_M` is pinned: every committed plan binds its hash (`harness_sarvam_total.price_table_hash`), so a row
added there would change them all. The advisor model is therefore priced from this table alone. The shim passes it to the same
`SarvamConfig` and `SarvamTransport` as `extra_prices`, so the same reserve-before-send rule, the same ledger and the same INR 10000 total
apply, and the pinned table never changes. The table is bound by its own hash, which a plan that uses the advisor must state.

Prices are INR per 1M tokens (input, output), listed WITHOUT GST (GST is added by the transport), cached-input discounts ignored.
PROVISIONAL: read from docs.sarvam.ai/api/getting-started/pricing on 2026-12-31. Re-read the page before any run that uses the advisor.
"""
import hashlib
import json

from . import sarvam_adapter as v1

ADVISOR_PRICES_INR_PER_M = {
    'glm5.3': (126.0, 390.0),
}


def price_table_hash():
    body = json.dumps({'prices': {k: list(v) for k, v in sorted(ADVISOR_PRICES_INR_PER_M.items())}, 'gst': v1.GST_FACTOR}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()
