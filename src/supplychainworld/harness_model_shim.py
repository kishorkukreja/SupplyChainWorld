"""Model shim: a local OpenAI-compatible service in front of our adapters (harness stage 1c, issue #102).

Stock Pi gets this service as its only model provider, with a dummy key. Every model request from Pi (turns, compaction,
advisor, sub-agents) arrives here, and nothing else can reach a model. Real keys exist only in the Python process that
builds the shim, and only for the providers the plan names.

The money rules are enforced by the EXISTING guards, not by new copies of them:
* OpenRouter models are admitted only through `llm_adapter.AdapterConfig` (ids ending in ':free', USD 0 ceiling).
* Sarvam models are admitted only through `sarvam_adapter.SarvamConfig` (price-table ids) and every call goes through
  `SarvamTransport` (reserve the worst case before sending, hard cap INR 10000 IN TOTAL across all runs, one committed project ledger: `harness_sarvam_total`).
* Both providers sit behind `eval19.Guard` (request cap, per-model breaker, throttle, private-marker scan).
* Calls go through `llm_adapter.chat_request` (bounded retries, error classes). Length-aware handling uses
  `llm_adapter_v2.LengthPolicy`, `is_cut_reply` and `LENGTH_NUDGE`: a cut reply is retried at a larger output cap, never
  above the ceiling, and each retry is a counted, reserved call.
Anything unclear is refused and nothing is sent: unknown or missing model, a model not in the plan, a malformed request,
a provider with no transport, a stopped provider. USD (OpenRouter) and INR (Sarvam) are separate counters, never added.

This module has NO network code. The caller passes the base transports. Tests pass mocks. A live run needs Kish's go and a
committed plan, and builds its transports outside this module. Nothing here says anything about model ability.
"""
import fcntl
import hashlib
import hmac
import secrets
import json
import math
import os
import threading
import types
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import eval19 as ev
from . import llm_adapter as la
from . import llm_adapter_v2 as lv2
from . import nvidia_adapter as nv
from . import sarvam_prices_advisor as sap
from . import harness_sarvam_total as sat
from . import sarvam_adapter_v2 as sa

PROVIDERS = ('openrouter', 'sarvam', 'nvidia')
FREE_PROVIDERS = ('openrouter', 'nvidia')           # no INR is counted; a reported cost stops the provider
FINISH_REASONS = frozenset({'stop', 'length', 'tool_calls', 'function_call', 'content_filter', 'error'})   # the only finish reasons a diagnostic row may carry
TOKEN_CLAMP = 10 ** 9
MAX_REQUEST_BYTES = 2_000_000
FORWARDED_FIELDS = ('messages', 'tools', 'tool_choice', 'temperature')
PHASE = 'run'


class PlanError(ValueError):
    pass


def assumed_prices_hash(table):
    """The hash a plan must state for its ASSUMED prices (a stated assumption, not a published price): sorted, with the GST factor."""
    body = json.dumps({'assumed_prices': {k: [float(x) for x in v] for k, v in sorted(table.items())}, 'gst': sa.GST_FACTOR}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(body.encode()).hexdigest()


def _check_assumed(table, sha):
    """ASSUMED prices (for a model whose published price is introductory and whose next price is unknown). Only Sarvam models of the pinned table, never CHEAPER
    than the pinned price (an assumption can only make the ledger count more), at most 10 times it, and the plan must state the table's hash."""
    if table is None:
        return {}
    if not isinstance(table, dict) or not table:
        raise PlanError('assumed_prices must be a non-empty {model: (input, output)} table')
    out = {}
    for model, pair in table.items():
        if model not in sa.PRICES_INR_PER_M or not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise PlanError('an assumed price is {model of the pinned Sarvam table: (input, output)}')
        for x, pinned in zip(pair, sa.PRICES_INR_PER_M[model]):
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < pinned or x > 10 * pinned:
                raise PlanError('an assumed price is at least the pinned price and at most 10 times it')
        out[model] = (float(pair[0]), float(pair[1]))
    if sha != assumed_prices_hash(out):
        raise PlanError('the plan must state the assumed price table hash (it differs or is missing)')
    return out


class Plan:
    """The models a run may use. Built only through the adapters' own guards, so a bad entry cannot exist."""

    def __init__(self, models, *, cap_inr=sa.CAP_INR, max_requests=500, max_output_tokens=1024, length_policy=None,
                 max_retries=3, advisor_price_sha256=None, assumed_prices=None, assumed_prices_sha256=None):
        if not isinstance(models, (list, tuple)) or not models:
            raise PlanError('the plan needs a non-empty list of models')
        self.cap_inr, self.max_requests, self.max_retries = cap_inr, max_requests, max_retries
        self.advisors, self.advisor_price_sha256 = set(), advisor_price_sha256
        self.assumed_prices, self.assumed_prices_sha256 = _check_assumed(assumed_prices, assumed_prices_sha256), assumed_prices_sha256
        self.length_policy = length_policy or lv2.LengthPolicy()
        self.models, self.configs, self.translation = {}, {}, {}
        for entry in models:
            if not isinstance(entry, dict) or set(entry) - {'id', 'provider', 'translation', 'role'}:
                raise PlanError('a model entry is {id, provider, translation?, role?}')
            mid, provider, tr = entry.get('id'), entry.get('provider'), entry.get('translation')
            role = entry.get('role')
            if role not in (None, 'advisor'):
                raise PlanError('role must be null or advisor')
            if role == 'advisor':
                # the advisor is priced from its own table, never from the pinned one, and only on Sarvam; the plan must state the table's hash
                if provider != 'sarvam' or mid not in sap.ADVISOR_PRICES_INR_PER_M or len(self.advisors) >= 1:
                    raise PlanError('the advisor must be one Sarvam model of the advisor price table %s' % sorted(sap.ADVISOR_PRICES_INR_PER_M))
                if advisor_price_sha256 != sap.price_table_hash():
                    raise PlanError('the plan must state the advisor price table hash (it differs or is missing)')
                self.advisors.add(mid)
            if provider not in PROVIDERS or not isinstance(mid, str):
                raise PlanError('provider must be one of %s and id a string' % (PROVIDERS,))
            if mid in self.models:
                raise PlanError('duplicate model %r' % mid)
            if tr not in (None, 'json_in_text'):
                raise PlanError('translation must be null or json_in_text')
            try:
                if provider == 'openrouter':
                    cfg = la.AdapterConfig(mid, max_output_tokens=max_output_tokens, max_retries=max_retries)
                elif provider == 'nvidia':
                    cfg = nv.NvidiaConfig(mid, max_output_tokens=max_output_tokens, max_retries=max_retries)
                else:
                    cfg = sa.SarvamConfig(mid, cap_inr=cap_inr, max_output_tokens=max_output_tokens, max_retries=max_retries,
                                          extra_prices=({**(sap.ADVISOR_PRICES_INR_PER_M if role == 'advisor' else {}), **self.assumed_prices} or None))
            except (la.ModelNotAllowedError, ValueError) as exc:
                raise PlanError('model %r refused by its adapter: %s' % (mid, exc)) from exc
            self.models[mid], self.configs[mid], self.translation[mid] = provider, cfg, tr
        self.max_output_tokens = max_output_tokens
        self.models, self.configs, self.translation = (types.MappingProxyType(d) for d in (self.models, self.configs, self.translation))

    def extra_prices(self):
        """The prices that replace the pinned ones for this run: the advisor's own table (when there is an advisor) and the ASSUMED prices, if any."""
        return {**(sap.ADVISOR_PRICES_INR_PER_M if self.advisors else {}), **self.assumed_prices} or None

    def as_dict(self):
        """Machine-independent description, for the config hash and the run record."""
        return {'models': [dict({'id': m, 'provider': p, 'translation': self.translation[m]}, **({'role': 'advisor'} if m in self.advisors else {}))
                           for m, p in sorted(self.models.items())],
                **({'advisor_price_sha256': self.advisor_price_sha256} if self.advisors else {}),
                **({'assumed_prices': {k: list(v) for k, v in sorted(self.assumed_prices.items())}, 'assumed_prices_sha256': self.assumed_prices_sha256}
                   if self.assumed_prices else {}),
                'cap_inr': self.cap_inr, 'max_requests': self.max_requests, 'max_output_tokens': self.max_output_tokens,
                'max_retries': self.max_retries, 'length_policy': self.length_policy.as_dict()}


def no_transport(request):
    """Used when a provider has no transport: nothing is sent."""
    return 599, {}, json.dumps({'error': {'message': 'no transport configured for this provider; not sent', 'code': 599}}).encode()


def translate_json_in_text(content, tool_names):
    """For a model without native tool calls: read a reply that is JSON like {"tool": name, "arguments": {...}}.
    Returns an OpenAI tool_call dict, or None when the text is not exactly such a call (never guesses)."""
    if not isinstance(content, str):
        return None
    text = content.strip()
    if text.startswith('```'):
        text = text.strip('`')
        text = text[text.index('\n') + 1:] if '\n' in text else text
        text = text.strip().rstrip('`').strip()
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    name = data.get('tool', data.get('name'))
    args = data.get('arguments', data.get('args', {}))
    if not isinstance(name, str) or name not in tool_names or not isinstance(args, dict):
        return None
    if set(data) - {'tool', 'name', 'arguments', 'args'}:
        return None
    return {'id': 'call_t1', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}


# HTTP 4xx statuses that clearly mean "the provider refused the request before generating anything". Any other 4xx (408
# request timeout, 499 client closed, 409, 425, 5xx-like oddities) may have been processed and billed.
CLEARLY_NOT_BILLED = frozenset({400, 401, 403, 404, 405, 413, 415, 422, 429})


class BillingSafeTransport:
    """Sits under the frozen `SarvamTransport` (which stays as it is). Only a status that is a real int and is 200, 402 or a
    clear pre-generation refusal passes through unchanged. Everything else (another 4xx such as 408 or 499, a float, a bool,
    a string, a malformed return) is reported upward as a 504, which the frozen transport counts at the worst case. 402 is
    credits exhausted, handled by the frozen transport. A base that raises already keeps the worst case."""

    def __init__(self, base):
        self.base = base

    def __call__(self, request):
        out = self.base(request)
        if not (isinstance(out, tuple) and len(out) == 3):
            return 504, {}, b'{}'
        status, headers, raw = out
        if type(status) is int and (status in (200, 402) or status in CLEARLY_NOT_BILLED or not 100 <= status < 600):
            return status, headers, raw
        return 504, headers, raw if isinstance(raw, bytes) else b'{}'


class ModelShim:
    def __init__(self, plan, transports=None, *, keys=None, ledger_dir=None, sleep=time.sleep, clock=time.monotonic,
                 min_interval=ev.MIN_INTERVAL_SECONDS, sarvam_remote_ref=sat.DEFAULT_REMOTE_REF):
        self.plan, self._keys = plan, dict(keys or {})
        self._sleep, self._clock = sleep, clock
        transports = dict(transports or {})
        self._lock = threading.RLock()
        if 'sarvam' in plan.models.values() and not ledger_dir:
            raise ValueError('a plan with a Sarvam model needs a ledger_dir: without it a restart would give the cap back')
        self._lockfile = None
        if ledger_dir:                       # one shim per ledger directory: two would each see only their own spend
            os.makedirs(ledger_dir, exist_ok=True)
            self._lockfile = open(os.path.join(ledger_dir, 'shim.lock'), 'w')
            try:
                fcntl.flock(self._lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError('another shim already uses this ledger directory') from exc
        self._has_transport = {p: transports.get(p) is not None for p in PROVIDERS}
        self._total_lock = None
        if 'sarvam' in plan.models.values():
            # INR 10000 is a TOTAL across all runs: the one committed project ledger, never a per-run file. Anything wrong
            # with it raises LedgerRefused and the shim does not start.
            self._total_lock = sat.lock_total_ledger()
            try:
                self.spend = sat.open_total_spend(plan.cap_inr, remote_ref=sarvam_remote_ref)
            except Exception:
                self._total_lock.close()
                raise
        else:
            self.spend = sat.RefusingSpend()         # no Sarvam model in the plan: a Sarvam call can never be reserved
        self.guards = {}
        for provider in PROVIDERS:
            base = transports.get(provider) or no_transport
            if provider == 'sarvam':
                base = sa.SarvamTransport(BillingSafeTransport(base), self.spend, extra_prices=plan.extra_prices())
            self.guards[provider] = ev.Guard(base, total_cap=plan.max_requests, sleep=sleep, clock=clock, min_interval=min_interval,
                                             ledger_path=f'{ledger_dir}/{provider}_requests.jsonl' if ledger_dir else None,
                                             private_strings=[k for k in self._keys.values() if k])
            self.guards[provider].phase = PHASE
            if ledger_dir and os.path.exists(f'{ledger_dir}/{provider}_requests.jsonl'):   # the request cap survives a restart
                with open(f'{ledger_dir}/{provider}_requests.jsonl') as fh:
                    n = sum(1 for line in fh if line.strip())
                self.guards[provider].used_total = n
                self.guards[provider].used_phase[PHASE] = n
        self.stopped = {}                       # provider -> reason
        self.request_log = []                   # one dict per logical request: timings, statuses and token counts only (never a prompt or a reply)
        self._t_start = self._clock()
        self.counts = {p: {'requests': 0, 'refused': 0, 'cut_replies': 0, 'translated': 0} for p in PROVIDERS}
        self.advisor = {'requests': 0, 'inr': 0.0}      # advice spend, kept apart (it is also inside the Sarvam total, never added twice)
        self.usd_reported = 0.0                 # OpenRouter only, as reported; the rule is that it stays 0

    def close(self):
        """Release the file locks (a restart, or the end of a run). The ledgers stay as written."""
        self.spend.close()                            # a closed shim holds no lock, so it must not spend any more
        for lock in (self._lockfile, self._total_lock):
            if lock is not None and not lock.closed:
                lock.close()

    # ---- accounting views (separate currencies, never added)
    def accounting(self):
        return {'openrouter': dict(self.counts['openrouter'], usd_reported=self.usd_reported, usd_ceiling=0.0,
                                   stopped=self.stopped.get('openrouter'), model_stopped=dict(self.guards['openrouter'].stopped)),
                'nvidia': dict(self.counts['nvidia'], usd_ceiling=0.0, route=nv.ROUTE,
                               stopped=self.stopped.get('nvidia'), model_stopped=dict(self.guards['nvidia'].stopped)),
                'sarvam': dict(self.counts['sarvam'], inr_spent=round(self.spend.spent_inr, 6), inr_cap=self.spend.cap_inr, run_allowance_inr=self.plan.cap_inr, inr_total_cap=sat.TOTAL_CAP_INR,
                               stopped=self.stopped.get('sarvam') or self.spend.exhausted, model_stopped=dict(self.guards['sarvam'].stopped),
                               **({'advisor_requests': self.advisor['requests'], 'advisor_inr': round(self.advisor['inr'], 6)} if self.plan.advisors else {}))}

    # ---- one request
    @staticmethod
    def _error(status, message, provider=None):
        return status, {'error': {'message': message, 'type': 'shim_refusal', 'code': status}}

    def _log_request(self, provider, model, started, *, res=None, status=None, error=None, usage=None, choice=None, cut=None):
        """A diagnostic row for one logical request: when it started (seconds into the shim's life), how long it took, how many HTTP tries and which
        statuses, the token counts as reported, the finish reason, the error class. No text of any kind: the rows go into committed records."""
        row = {'model': model, 'provider': provider, 'start_s': round(started - self._t_start, 2), 'status': status}
        if res is not None:
            row.update(latency_ms=round(res.get('total_latency_ms', res.get('latency_ms', 0.0))), http_requests=res.get('http_requests'),
                       retry_statuses=[r.get('after_status') for r in res.get('retries') or []])
        if error is not None:
            row['error'] = type(error).__name__ if not isinstance(error, str) else error[:60]
        if usage:
            row.update({k: min(max(usage[k], 0), TOKEN_CLAMP) for k in ('prompt_tokens', 'completion_tokens')
                        if isinstance(usage.get(k), (int, float)) and not isinstance(usage.get(k), bool) and usage[k] == usage[k]})
        if isinstance(choice, dict):
            fr = choice.get('finish_reason')
            row['finish_reason'] = fr if fr in FINISH_REASONS else 'other'      # an allow-list: the value comes from the model and the row is committed
        if cut is not None:
            row['cut'] = bool(cut)
        if len(self.request_log) < 2000:
            self.request_log.append(row)

    def _refuse(self, provider, status, message):
        if provider:
            self.counts[provider]['refused'] += 1
        return self._error(status, message)

    def parse(self, raw):
        """Validate what Pi sent. Returns (request, None) or (None, (status, message))."""
        if len(raw) > MAX_REQUEST_BYTES:
            return None, (413, 'request too large; not sent')
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return None, (400, 'request is not JSON; not sent')
        if not isinstance(body, dict):
            return None, (400, 'request is not an object; not sent')
        model = body.get('model')
        if not isinstance(model, str) or model not in self.plan.models:
            return None, (403, 'model is not in the plan; not sent')
        msgs = body.get('messages')
        if not isinstance(msgs, list) or not msgs or not all(isinstance(m, dict) and isinstance(m.get('role'), str) for m in msgs):
            return None, (400, 'messages must be a non-empty list of role objects; not sent')
        tools = body.get('tools')
        if tools is not None and (not isinstance(tools, list) or not all(isinstance(t, dict) for t in tools)):
            return None, (400, 'tools must be a list; not sent')
        asked = body.get('max_completion_tokens', body.get('max_tokens'))
        if asked is not None and (type(asked) is not int or asked < 1):
            return None, (400, 'max tokens must be a positive integer; not sent')
        cap = min(asked or self.plan.max_output_tokens, self.plan.max_output_tokens)
        temp = body.get('temperature', 0)
        if isinstance(temp, bool) or not isinstance(temp, (int, float)):
            return None, (400, 'temperature must be a number; not sent')
        return {'model': model, 'messages': msgs, 'tools': tools or [], 'cap': cap, 'stream': bool(body.get('stream')),
                'temperature': float(temp)}, None

    def complete(self, req):
        try:
            return self._complete(req)
        except Exception as exc:  # noqa: BLE001 - a transport bug must not print a key; only the class name is kept
            return 502, {'error': {'message': 'shim error: ' + type(exc).__name__, 'type': 'shim_error', 'code': 502}}

    def _complete(self, req):
        """One logical completion. For the advisor model the spend is measured from the ledger itself around the whole call (every retry of a cut
        reply and any worst-case reservation included), kept apart in `self.advisor`, and the answer carries it as `usage.cost_inr` so the
        asking side can record it per episode. It is part of the Sarvam total, never added to it a second time."""
        if req['model'] not in self.plan.advisors:
            return self._complete_one(req)
        with self._lock:
            before = self.spend.spent_inr
            try:
                status, body = self._complete_one(req)
            finally:
                spent = max(0.0, self.spend.spent_inr - before)
                self.advisor['requests'] += 1
                self.advisor['inr'] += spent
            if status == 200 and isinstance(body.get('usage'), dict):
                body['usage']['cost_inr'] = round(spent, 6)
            return status, body

    def _complete_one(self, req):
        """Run one logical completion for a validated request. Returns (status, openai_body)."""
        model = req['model']
        provider, cfg = self.plan.models[model], self.plan.configs[model]
        with self._lock:
            if provider in self.stopped:
                return self._refuse(provider, 402, 'provider stopped: %s; not sent' % self.stopped[provider])
            if provider == 'sarvam' and self.spend.exhausted:
                return self._refuse(provider, 402, 'sarvam spend stopped: %s; not sent' % self.spend.exhausted)
            key = self._keys.get(provider, '')
            if not self._has_transport[provider] or not key:
                return self._refuse(provider, 503, 'provider has no transport or no key; not sent')
            guard, pol = self.guards[provider], self.plan.length_policy
            guard.model = model
            cfg.temperature = req['temperature']
            messages, cuts = list(req['messages']), 0
            while True:
                cap = pol.cap_for(req['cap'], cuts)
                self.counts[provider]['requests'] += 1
                t_req = self._clock()
                try:
                    res = la.chat_request(cfg, messages, req['tools'], transport=guard, api_key=key, sleep=self._sleep,
                                          clock=self._clock, max_tokens=cap)
                except la.RateLimitedError as exc:
                    self._log_request(provider, model, t_req, status=429, error=exc)
                    return 429, self._wrap_error(429, exc, key)
                except la.ContextLimitError as exc:
                    self._log_request(provider, model, t_req, status=400, error=exc)
                    return 400, self._wrap_error(400, exc, key)
                except la.AdapterError as exc:
                    self._log_request(provider, model, t_req, status=int(str(exc)[5:8]) if str(exc).startswith('HTTP ') and str(exc)[5:8].isdigit() else 502, error=exc)
                    if str(exc).startswith('HTTP 402'):
                        if provider in FREE_PROVIDERS:
                            self.stopped[provider] = 'the provider answered 402'
                        return 402, self._wrap_error(402, exc, key)
                    refused = guard.refused
                    guard.refused = None
                    return (403 if refused else 502), self._wrap_error(403 if refused else 502, exc if not refused else refused, key)
                body = res['body']
                choices = body.get('choices')
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) \
                        or not isinstance(choices[0].get('message'), dict):
                    return 502, self._wrap_error(502, 'response has no choices[0].message', key)
                usage = la.extract_usage(body)
                if provider in FREE_PROVIDERS and usage and usage.get('reported_cost_usd', 0) > 0:
                    self.usd_reported += usage['reported_cost_usd']
                    self.stopped[provider] = 'a non-zero cost was reported; the USD ceiling is 0'
                choice = choices[0]
                self._log_request(provider, model, t_req, res=res, status=200, usage=usage, choice=choice, cut=lv2.is_cut_reply(choice, choice['message']))
                if lv2.is_cut_reply(choice, choice['message']):
                    self.counts[provider]['cut_replies'] += 1
                    if cuts < pol.max_length_nudges and provider not in self.stopped and not (provider == 'sarvam' and self.spend.exhausted):
                        cuts += 1
                        messages = list(req['messages']) + [{'role': 'user', 'content': lv2.LENGTH_NUDGE}]
                        continue
                return 200, self._shape(body, model, req)

    def _wrap_error(self, status, exc, key):
        return {'error': {'message': la.redact_text(str(exc), tuple(self._keys.values()) + (key,))[:300], 'type': 'shim_error', 'code': status}}

    def _shape(self, body, model, req):
        """What Pi receives: only the fields it needs, redacted, with the model it asked for."""
        choice = body['choices'][0]
        msg = dict(choice['message'])
        msg = {'role': 'assistant', 'content': msg.get('content') if isinstance(msg.get('content'), str) else None,
               **({'tool_calls': msg['tool_calls']} if isinstance(msg.get('tool_calls'), list) and msg['tool_calls'] else {})}
        finish = choice.get('finish_reason') if isinstance(choice.get('finish_reason'), str) else 'stop'
        tr = self.plan.translation[model]
        if tr == 'json_in_text' and 'tool_calls' not in msg:
            names = {t.get('function', {}).get('name') for t in req['tools'] if isinstance(t.get('function'), dict)}
            call = translate_json_in_text(msg['content'], names)
            if call:
                msg, finish = {'role': 'assistant', 'content': None, 'tool_calls': [call]}, 'tool_calls'
                self.counts[self.plan.models[model]]['translated'] += 1
        usage = la.extract_usage(body) or {}
        out = {'id': 'shim-1', 'object': 'chat.completion', 'model': model,
               'choices': [{'index': 0, 'message': msg, 'finish_reason': finish}],
               'usage': {k: usage[k] for k in ('prompt_tokens', 'completion_tokens', 'total_tokens') if k in usage}}
        return la.redact(out, tuple(k for k in self._keys.values() if k))

    def handle(self, method, path, raw=b''):
        """HTTP-level entry. Returns (status, json_body)."""
        if method == 'GET' and path.rstrip('/') == '/v1/models':
            return 200, {'object': 'list', 'data': [{'id': m, 'object': 'model'} for m in sorted(self.plan.models)]}
        if method != 'POST' or path.rstrip('/') != '/v1/chat/completions':
            return self._error(404, 'not found')
        req, bad = self.parse(raw)
        if bad:
            return self._error(*bad)
        return self.complete(req)


# ------------------------------------------------------------------ the local HTTP service

def sse_chunks(body):
    """An OpenAI chat.completion as server-sent events (Pi asks for a stream; the adapters answer whole)."""
    choice, base = body['choices'][0], {'id': body['id'], 'object': 'chat.completion.chunk', 'model': body['model']}
    msg = choice['message']
    delta = {'role': 'assistant'}
    if msg.get('tool_calls'):
        delta['tool_calls'] = [dict(tc, index=i) for i, tc in enumerate(msg['tool_calls'])]
    else:
        delta['content'] = msg.get('content') or ''
    chunks = [dict(base, choices=[{'index': 0, 'delta': delta, 'finish_reason': None}]),
              dict(base, choices=[{'index': 0, 'delta': {}, 'finish_reason': choice['finish_reason']}]),
              dict(base, choices=[], usage=body.get('usage') or {})]
    return ''.join('data: %s\n\n' % json.dumps(c) for c in chunks) + 'data: [DONE]\n\n'


class ShimServer:
    """Local service for the Pi process our runner starts. Every request must carry the per-run token as a bearer key
    (Pi sends its configured apiKey that way), a Host of this server, and no Origin header (a browser always sends one on a
    cross-site request; Pi does not). The token is random per server, never logged, and never part of a run record."""

    def __init__(self, shim, port=0, token=None, expected_tools=None, request_hook=None):
        owner = self
        self.token = token or secrets.token_urlsafe(24)
        # expected_tools: {tool name: (description, input schema)}. When given, a request whose tool list differs from it in any
        # way is refused before any model sees it, the run is marked invalid, and every later request is refused too.
        self.expected_tools = expected_tools
        # request_hook(raw bytes) -> list of problems, called on every model request (the context package log and leak scan).
        # Any problem refuses the request, marks the run invalid and refuses every later request, like the tool list check.
        self.request_hook = request_hook
        self.violations = []
        self._check_lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            timeout = 30          # a client that promises more bytes than it sends cannot hold a thread for ever

            def log_message(self, *a):
                pass

            def _send(self, status, payload, ctype='application/json'):
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _allowed(self):
                if len(self.headers.get_all('Host') or []) != 1 or len(self.headers.get_all('Authorization') or []) > 1:
                    return self._send(400, {'error': {'message': 'duplicate or missing header; not sent', 'code': 400}}) and False
                port = owner._httpd.server_address[1]
                if self.headers.get('Host') not in ('127.0.0.1:%d' % port, 'localhost:%d' % port):
                    return self._send(403, {'error': {'message': 'host not allowed; not sent', 'code': 403}}) and False
                if self.headers.get('Origin') is not None:
                    return self._send(403, {'error': {'message': 'cross-origin request refused; not sent', 'code': 403}}) and False
                auth = self.headers.get('Authorization') or ''
                given = auth[7:] if auth.startswith('Bearer ') else ''
                if not hmac.compare_digest(given.encode(), owner.token.encode()):
                    return self._send(401, {'error': {'message': 'caller not recognised; not sent', 'code': 401}}) and False
                return True

            def do_GET(self):
                if not self._allowed():
                    return
                self._send(*owner.shim.handle('GET', self.path))

            def do_POST(self):
                if not self._allowed():
                    return
                try:
                    n = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > MAX_REQUEST_BYTES:
                    return self._send(413, {'error': {'message': 'request too large; not sent', 'code': 413}})
                raw = self.rfile.read(n)
                if owner.expected_tools is not None or owner.request_hook is not None:
                    problems = owner._tool_problems(raw)
                    if problems:
                        return self._send(409, {'error': {'message': 'tool list does not match the plan; not sent', 'code': 409}})
                status, body = owner.shim.handle('POST', self.path, raw)
                try:
                    stream = status == 200 and bool(json.loads(raw).get('stream'))
                except (ValueError, AttributeError):
                    stream = False
                if stream:
                    self._send(200, sse_chunks(body).encode(), 'text/event-stream')
                else:
                    self._send(status, body)

        self.shim = shim

        class Server(ThreadingHTTPServer):
            def handle_error(self, request, client_address):   # the default prints the traceback, which could carry a key
                pass

        self._httpd = Server(('127.0.0.1', port), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base_url(self):
        return 'http://127.0.0.1:%d/v1' % self._httpd.server_address[1]

    def _tool_problems(self, raw):
        with self._check_lock:                      # one check at a time, so a clean request cannot slip past a leaking one
            return self._tool_problems_locked(raw)

    def _tool_problems_locked(self, raw):
        from . import harness_mcp
        if self.violations:                         # fail closed: after one mismatch nothing more is sent
            return list(self.violations)
        problems = []
        if self.expected_tools is not None:
            try:
                tools = json.loads(raw).get('tools')
            except (ValueError, AttributeError):
                tools = None
            problems = harness_mcp.request_tool_problems(self.expected_tools, tools if tools is not None else [])
        if not problems and self.request_hook is not None:
            try:
                problems = list(self.request_hook(raw))
            except Exception as exc:           # a hook that fails is a problem, never a pass
                problems = ['request hook failed: %s' % type(exc).__name__]
        if problems:
            self.violations.extend(problems)
        return problems

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._httpd.shutdown()
        self._httpd.server_close()
