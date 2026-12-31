"""Sarvam price table and transport, version 2 (beside `sarvam_adapter`, which stays frozen and is not edited).

Why it exists: `sarvam_adapter.PRICES_INR_PER_M` has three models, and the frozen file cannot be edited. The harness needs two more
(`gemma4`, `deepseekv4.1-flash-1214`), so the price table, the config that admits a model and the transport that prices each call are
repeated here with the new rows. Everything else (the spend ledger, the cap, the stop events, the constants) is taken from the frozen
module unchanged, so there is one ledger, one cap (INR 10000 across all runs) and one set of rules. A test pins that the three old rows
are the same as in the frozen table.

Prices are INR per 1M tokens (input, output), listed WITHOUT GST (GST is added by `GST_FACTOR`), cached-input discounts ignored.
PROVISIONAL: read from docs.sarvam.ai/api/getting-started/pricing on 2026-12-31 (stored copy). `deepseekv4.1-flash-1214` and
`sarvam-105b` are introductory prices; the page gives an end date of the end of 2026 for 1214. Re-read the page before any run.
"""
import json

from . import llm_adapter as la
from . import sarvam_adapter as v1
from .sarvam_adapter import (CAP_INR, CHARS_PER_TOKEN_WORST, CREDENTIAL_ENV, DROPPED_REQUEST_FIELDS, ENDPOINT, GST_FACTOR,  # noqa: F401
                             STOP_EVENTS, USD_INR, SarvamModelNotAllowed, SarvamSpend)

PRICES_INR_PER_M = {
    'sarvam-105b': (10.0, 25.0),
    'glm5.3-flash': (13.5, 45.0),
    'deepseekv4.1-flash-1017': (14.0, 55.0),
    'deepseekv4.1-flash-1214': (14.0, 55.0),      # same price, limits and API as 1017 (Sarvam docs); only the checkpoint differs
    'gemma4': (35.0, 90.0),                       # Gemma 4 31B; reasoning off by default
}
NEW_IN_V2 = ('deepseekv4.1-flash-1214', 'gemma4')


def price_inr(model, prompt_tokens, completion_tokens, extra_prices=None):
    """Estimated cost in INR (GST included) for the given token counts. `extra_prices` is a separate table (the advisor's), never merged
    into `PRICES_INR_PER_M`, so the pinned table and its hash do not change."""
    pin, pout = {**PRICES_INR_PER_M, **(extra_prices or {})}[model]
    return (prompt_tokens * pin + completion_tokens * pout) / 1e6 * GST_FACTOR


class SarvamConfig(la.AdapterConfig):
    """AdapterConfig for a Sarvam model. Same limits and checks as the base class, but the model must be in the price table."""

    def __init__(self, model, *, cap_inr=CAP_INR, endpoint=ENDPOINT, extra_prices=None, **kw):
        table = {**PRICES_INR_PER_M, **(extra_prices or {})}
        if not isinstance(model, str) or model not in table:
            raise SarvamModelNotAllowed(f'model id {model!r} refused: not in the Sarvam price table {sorted(table)}')
        if not isinstance(cap_inr, (int, float)) or isinstance(cap_inr, bool) or not 0 < cap_inr <= CAP_INR:
            raise ValueError(f'cap_inr must be above 0 and at most {CAP_INR}')
        # the base class refuses non-free ids by design; build it on a stand-in id, then state the truth
        super().__init__('stand-in:free', endpoint=endpoint, cost_ceiling_usd=cap_inr / USD_INR, **kw)
        self.model = model
        self.free_basis = 'paid_capped_inr'
        self.pricing = {'currency': 'INR', 'per_million_tokens_input_output': list(table[model]),
                        'gst_factor': GST_FACTOR, 'status': 'PROVISIONAL, read from docs.sarvam.ai 2026-12-31'}
        self.cap_inr = float(cap_inr)


def _count(v):
    return v if type(v) is int and 0 <= v < 10 ** 9 else None


class SarvamTransport:
    """Base transport for Sarvam. Call it with a request dict; it returns (status, headers, body_bytes)."""

    def __init__(self, base, spend, extra_prices=None):
        self.base, self.spend = base, spend
        self.extra_prices = dict(extra_prices or {})        # the advisor's separate table; empty for every other use

    @staticmethod
    def _refuse(status, message):
        return status, {}, json.dumps({'error': {'message': message, 'code': status}}).encode()

    def __call__(self, request):
        try:
            body = json.loads(request['body'])
            model = body['model']
            max_tokens = body.get('max_tokens')
        except (ValueError, KeyError, TypeError):
            return self._refuse(400, 'sarvam transport: request body is not a chat request; not sent')
        if not isinstance(model, str) or model not in {**PRICES_INR_PER_M, **self.extra_prices}:
            return self._refuse(403, 'sarvam transport: model not in the price table; not sent')
        if _count(max_tokens) is None or max_tokens < 1:
            return self._refuse(400, 'sarvam transport: max_tokens missing or invalid; not sent')
        prompt_chars = len(request['body'])
        worst = price_inr(model, prompt_chars / CHARS_PER_TOKEN_WORST, max_tokens, self.extra_prices)
        rid = self.spend.reserve(model, worst)
        if rid is None:
            return self._refuse(402, 'sarvam spend cap: a call could pass the cap or credits are exhausted; not sent')
        for field in DROPPED_REQUEST_FIELDS:
            body.pop(field, None)
        sent = dict(request, body=json.dumps(body).encode())
        # If the base transport raises, the reservation stays counted at its worst case: the call may have been billed.
        status, headers, raw = self.base(sent)
        if status == 402:
            self.spend.settle(rid, model, 0.0, 'provider_402', event='credits_exhausted')
            return status, headers, raw
        if 400 <= status < 500:  # the provider refused the request: affirmative evidence that nothing was generated or billed
            self.spend.settle(rid, model, 0.0, 'rejected_not_billed')
            return status, headers, raw
        try:
            data = json.loads(raw.decode('utf-8', 'replace')) if status == 200 else None
        except ValueError:
            data = None
        if status != 200 or not isinstance(data, dict) or 'error' in data and not data.get('choices'):
            # a timeout (status 0), a 5xx, or a 200 we cannot read: the call may have been billed, so count the worst case
            self.spend.settle(rid, model, worst, 'unknown_billing_worst_case')
            return status, headers, raw
        usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
        pt, ct = _count(usage.get('prompt_tokens')), _count(usage.get('completion_tokens'))
        if pt is None or ct is None:  # no trustworthy usage: charge the worst case rather than guess low
            cost, basis = worst, 'worst_case_no_usage'
        else:
            cost, basis = price_inr(model, pt, ct, self.extra_prices), 'usage'
        # The cap holds as long as the provider bills no more than the request allowed. If it reports more, count what it
        # reports and stop every later call, so the overshoot is at most this one call and is visible in the ledger.
        over = basis == 'usage' and (ct > max_tokens or pt > prompt_chars / CHARS_PER_TOKEN_WORST)
        self.spend.settle(rid, model, cost, 'usage_exceeds_request_limits' if over else basis, pt, ct,
                          event='provider_exceeded_limits' if over else None)
        usage = dict(usage, cost=cost / USD_INR, cost_inr=cost, cost_basis='estimated from pinned INR price table')
        data['usage'] = usage
        return status, headers, json.dumps(data).encode()
