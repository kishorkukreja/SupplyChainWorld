"""Live HTTP transports for the model shim (issue #119 follow-up): the one place a request can leave the machine toward a model host.

The shim takes base transports, callables `transport(request) -> (status, headers, body_bytes)`. Everything that spends money or
sends a prompt goes through the shim (Sarvam also through `SarvamTransport` and the committed ledger, OpenRouter through the free-only
guard), and the shim calls one of the transports built here. Nothing else in the harness opens a connection to a model host.

What these transports refuse, before any socket is opened:
* Building the live pair at all unless every launch check passes (`harness_bare_gate`): plan committed and unchanged, price table
  re-read, ledger current, keys present by name, one run at a time, the owner's go for this plan, Pi pinned. The public builder takes
  no gate and no check argument; a private builder with those arguments exists for tests, and a test fails if anything else calls it.
* A request whose URL is not exactly the provider's own endpoint, whose headers are not exactly Content-Type and an Authorization
  Bearer, that carries a control character, or whose body is not bytes or is over the size cap.
* A call after the owner-go file stops naming this plan or the committed plan changes (both are checked again on EVERY request, so
  deleting the file or editing the plan stops a run).
* A request body whose model is not one of the plan's models for that provider (defence in depth: the free-only and price guards
  live in the shim, but a transport that is called directly still cannot name a paid OpenRouter model or an unlisted Sarvam one).
The `HttpTransport` class checks its own connect URL in the constructor (live: exactly the provider's endpoint; stand-in: plain http
on a loopback address), so a transport for another host cannot be made even with the private token. Python cannot hide a module
constant: this is a guard against mistakes and a test, not a lock against code that sets out to bypass it. A response is read in
pieces under a total deadline, so a host that dribbles bytes cannot hold a call open past it.
Live hosts are fixed constants over https. Redirects are never followed (a redirect would carry the key to another host), only the
two named hosts are ever contacted, the response is capped, and error text carries the exception class only: never a header, a key,
a prompt or a body. A refused call answers 403 with the words "not sent"; 403 is a status the Sarvam billing guard treats as
not billed, and the per-model breaker stops a model after two in a row.

`build_standin_transports` is the test path: loopback addresses only, plain http, no gate, because it cannot reach a real host.
The two builders are the only ways to make a transport. This file makes no call at import and none until a transport is called.
"""
import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import harness_bare_check as bc
from . import harness_bare_gate as gate_mod

PROVIDERS = ('openrouter', 'sarvam', 'nvidia')
ENDPOINTS = {'openrouter': 'https://openrouter.ai/api/v1/chat/completions', 'sarvam': 'https://api.sarvam.ai/v2/chat/completions',
             'nvidia': 'https://integrate.api.nvidia.com/v1/chat/completions'}
LIVE_HOSTS = {'openrouter': 'openrouter.ai', 'sarvam': 'api.sarvam.ai', 'nvidia': 'integrate.api.nvidia.com'}
LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '[::1]', '::1')
MAX_REQUEST_BYTES = 2_000_000
MAX_RESPONSE_BYTES = 4_000_000
TOTAL_DEADLINE_SECONDS = 180            # a whole call, connect to last byte
CHUNK = 16384
# exactly the fields `llm_adapter.chat_request` builds; anything else (OpenRouter `models` fallbacks, `route`, `provider`) is refused
BODY_KEYS = frozenset({'model', 'messages', 'temperature', 'max_tokens', 'tools', 'tool_choice', 'parallel_tool_calls'})
LOOPBACK = ('127.0.0.1', 'localhost', '::1')
ALLOWED_REQUEST_HEADERS = ('Content-Type', 'Authorization')
KEPT_RESPONSE_HEADERS = ('retry-after', 'content-type')
_BUILD = object()


def _no_duplicate_keys(pairs):
    """A body that names a key twice is refused: servers differ on which one wins, and the check reads only the last."""
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError('duplicate key')
        out[k] = v
    return out


class TransportRefused(RuntimeError):
    pass


class GateRefused(TransportRefused):
    pass


def _refusal(why):
    return 403, {}, json.dumps({'error': {'message': 'transport refused: %s; not sent' % why, 'code': 403}}).encode()


def _clean_headers(headers):
    if not isinstance(headers, dict) or not headers:
        return None
    out = {}
    for k, v in headers.items():
        if k not in ALLOWED_REQUEST_HEADERS or not isinstance(v, str) or any(c in v for c in '\r\n\0'):
            return None
        out[k] = v
    if set(out) != set(ALLOWED_REQUEST_HEADERS) or not out['Authorization'].startswith('Bearer ') or len(out['Authorization']) < 12:
        return None
    return out


def _opener(live):
    """An opener with only the handlers it needs: no redirect, no file or ftp, https only when live, no proxy for loopback."""
    op = urllib.request.OpenerDirector()
    if live:
        ctx = ssl.create_default_context()
        for h in (urllib.request.ProxyHandler(urllib.request.getproxies()), urllib.request.HTTPSHandler(context=ctx)):
            op.add_handler(h)
    else:
        op.add_handler(urllib.request.ProxyHandler({}))
        op.add_handler(urllib.request.HTTPHandler())
    op.add_handler(urllib.request.HTTPDefaultErrorHandler())
    op.add_handler(urllib.request.HTTPErrorProcessor())       # a 3xx stays a 3xx: there is no redirect handler
    return op


class HttpTransport:
    def __init__(self, provider, connect_url, *, live, still_ok, timeout, token=None, total_deadline=TOTAL_DEADLINE_SECONDS):
        if token is not _BUILD:
            raise TransportRefused('make transports with build_live_transports or build_standin_transports')
        if provider not in PROVIDERS or not isinstance(live, bool):
            raise TransportRefused('unknown provider')
        if live:
            if connect_url != ENDPOINTS[provider] or not callable(still_ok):
                raise TransportRefused('a live transport connects only to its provider\'s endpoint and needs the per-request check')
        else:
            parts = urlsplit(connect_url) if isinstance(connect_url, str) else None
            if parts is None or parts.scheme != 'http' or parts.hostname not in LOOPBACK or parts.username or parts.password:
                raise TransportRefused('a stand-in url must be plain http on a loopback address')
        for name, v in (('timeout', timeout), ('total_deadline', total_deadline)):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 < v <= 3600:
                raise TransportRefused('%s must be above 0 and at most 3600 seconds' % name)
        self.provider, self.canonical, self.connect_url, self.live = provider, ENDPOINTS[provider], connect_url, live
        self.still_ok, self.timeout, self.total_deadline = still_ok, timeout, total_deadline
        self.models = frozenset(m['id'] for m in bc.RUNNABLE_MODELS if m['provider'] == provider)
        self._opener = _opener(live)
        self._lock = threading.Lock()
        self.calls = self.refused = self.sent = 0

    def _count(self, field):
        with self._lock:
            setattr(self, field, getattr(self, field) + 1)

    def __call__(self, request):
        self._count('calls')
        why = self._why_not(request)
        if why:
            self._count('refused')
            return _refusal(why)
        headers = _clean_headers(request['headers'])
        req = urllib.request.Request(self.connect_url, data=request['body'], headers=headers, method='POST')
        self._count('sent')
        deadline = time.monotonic() + self.total_deadline
        try:
            with self._opener.open(req, timeout=min(self.timeout, self.total_deadline)) as resp:
                return self._answer(resp.status, resp.headers, resp, deadline)
        except urllib.error.HTTPError as exc:
            return self._answer(exc.code, exc.headers, exc, deadline)
        except Exception as exc:  # noqa: BLE001 - network failures answer 0 with the class only, as the existing transport does
            return 0, {}, json.dumps({'error': {'message': type(exc).__name__}}).encode()

    def _why_not(self, request):
        if self.still_ok is not None:
            try:
                if self.still_ok() is not True:
                    return 'the run is no longer authorized'
            except Exception:  # noqa: BLE001 - anything unclear is a refusal
                return 'the authorization could not be checked'
        if not isinstance(request, dict) or request.get('url') != self.canonical:
            return 'the url is not this provider\'s endpoint'
        body = request.get('body')
        if not isinstance(body, bytes) or not 0 < len(body) <= MAX_REQUEST_BYTES:
            return 'the body is not bytes within the size cap'
        if _clean_headers(request.get('headers')) is None:
            return 'the headers are not exactly Content-Type and a Bearer Authorization'
        try:
            parsed = json.loads(body, object_pairs_hook=_no_duplicate_keys)
        except (ValueError, RecursionError):
            return 'the body is not a JSON object'
        if not isinstance(parsed, dict) or set(parsed) - BODY_KEYS:
            return 'the body has a field the adapter does not send (for example fallback models or routing)'
        if parsed.get('model') not in self.models:
            return 'the model is not one of the plan\'s models for this provider'
        return None

    def _answer(self, status, headers, stream, deadline):
        """Read the body in pieces so that neither a slow trickle nor a huge body can hold the call past its limits."""
        read = getattr(stream, 'read1', None) or stream.read
        parts, size = [], 0
        try:
            while size <= MAX_RESPONSE_BYTES:
                if time.monotonic() > deadline:
                    return 0, {}, json.dumps({'error': {'message': 'DeadlineExceeded'}}).encode()
                chunk = read(CHUNK)
                if not chunk:
                    break
                parts.append(chunk)
                size += len(chunk)
        except (OSError, socket.timeout, ValueError):
            return 0, {}, json.dumps({'error': {'message': 'ReadFailed'}}).encode()
        raw = b''.join(parts)
        if len(raw) > MAX_RESPONSE_BYTES:
            return 502, {}, json.dumps({'error': {'message': 'response over the size cap', 'code': 502}}).encode()
        kept = {k: v for k, v in dict(headers or {}).items() if isinstance(k, str) and k.lower() in KEPT_RESPONSE_HEADERS}
        return (status if isinstance(status, int) else 0), kept, raw

    def stats(self):
        with self._lock:
            return {'provider': self.provider, 'live': self.live, 'calls': self.calls, 'refused': self.refused, 'sent': self.sent}


def _build_live_transports(gate, still_ok, providers=PROVIDERS, timeout=120):
    """The builder with its two seams: the gate and the per-request check. Only tests call this (a test fails if anything else does)."""
    if not isinstance(providers, (list, tuple)) or not providers or any(p not in PROVIDERS for p in providers):
        raise TransportRefused('providers must be a non-empty subset of %s' % (PROVIDERS,))
    checks = gate()
    if (not isinstance(checks, list) or not checks or not all(isinstance(c, dict) and c.get('ok') is True and isinstance(c.get('name'), str)
                                                              for c in checks)):
        names = [c.get('name', '?') if isinstance(c, dict) else '?' for c in checks if not (isinstance(c, dict) and c.get('ok') is True)] \
            if isinstance(checks, list) else ['gate returned something other than a list of checks']
        raise GateRefused('launch checks failed: %s' % ', '.join(map(str, names)) if names else 'launch checks returned nothing')
    return {p: HttpTransport(p, ENDPOINTS[p], live=True, still_ok=still_ok, timeout=timeout, token=_BUILD) for p in providers}


def build_live_transports(providers=PROVIDERS, timeout=120):
    """The transports for a real run. Refuses, before any socket is opened, unless every launch check holds right now, and checks the
    owner's go and the committed plan again before every request. Takes no gate or check argument."""
    return _build_live_transports(gate_mod.check, gate_mod.still_authorized, providers, timeout)


MODEL_LIST_MAX_BYTES = 8_000_000
MODEL_LIST_URL = 'https://openrouter.ai/api/v1/models'          # public: no key, no model call


def fetch_public_model_list(urlopen=None, timeout=30):
    """The `data` list of OpenRouter's public models endpoint, for the launch check that a model is still listed as free. One GET with no key
    and no model call. Any failure raises (the check then refuses)."""
    opener = urlopen or _opener(True).open                 # https only, no redirect, the proxy of the environment
    req = urllib.request.Request(MODEL_LIST_URL, headers={'User-Agent': 'harness-bare-launch-check'})
    with opener(req, timeout=timeout) as resp:
        raw = resp.read(MODEL_LIST_MAX_BYTES + 1)
    if len(raw) > MODEL_LIST_MAX_BYTES:
        raise ValueError('the public model list is larger than %d bytes' % MODEL_LIST_MAX_BYTES)
    body = json.loads(raw.decode('utf-8'))
    data = body.get('data') if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise ValueError('the public model list has no data')
    return data


def build_standin_transports(urls, timeout=30):
    """Transports to local stand-in servers. `urls` maps provider to an http URL on a loopback address. No gate, because none of
    these can reach a real host; the constructor refuses anything else."""
    if not isinstance(urls, dict) or not urls or any(p not in PROVIDERS for p in urls):
        raise TransportRefused('urls must map providers to loopback urls')
    return {p: HttpTransport(p, url, live=False, still_ok=None, timeout=timeout, token=_BUILD) for p, url in urls.items()}
