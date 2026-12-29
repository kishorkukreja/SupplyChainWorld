"""Live HTTP transports for the model shim (issue #119 follow-up): the one place a request can leave the machine toward a model host.

The shim takes base transports, callables `transport(request) -> (status, headers, body_bytes)`. Everything that spends money or
sends a prompt goes through the shim (Sarvam also through `SarvamTransport` and the committed ledger, OpenRouter through the free-only
guard), and the shim calls one of the transports built here. Nothing else in the harness opens a connection to a model host.

What these transports refuse, before any socket is opened:
* Building the live pair at all unless every launch check passes (`harness_bare_gate`): plan committed and unchanged, price table
  re-read, ledger current, keys present by name, one run at a time, the owner's go for this plan, Pi pinned.
* A request whose URL is not exactly the provider's own endpoint, whose headers are not exactly Content-Type and an Authorization
  Bearer, that carries a control character, or whose body is not bytes or is over the size cap.
* A call after the owner-go file stops naming this plan (the go is checked again on EVERY request, so deleting the file stops a run).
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
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import harness_bare_gate as gate_mod

PROVIDERS = ('openrouter', 'sarvam')
ENDPOINTS = {'openrouter': 'https://openrouter.ai/api/v1/chat/completions', 'sarvam': 'https://api.sarvam.ai/v2/chat/completions'}
LIVE_HOSTS = {'openrouter': 'openrouter.ai', 'sarvam': 'api.sarvam.ai'}
LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '[::1]', '::1')
MAX_REQUEST_BYTES = 2_000_000
MAX_RESPONSE_BYTES = 4_000_000
ALLOWED_REQUEST_HEADERS = ('Content-Type', 'Authorization')
KEPT_RESPONSE_HEADERS = ('retry-after', 'content-type')
_BUILD = object()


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
    def __init__(self, provider, connect_url, *, live, still_ok, timeout, token=None):
        if token is not _BUILD:
            raise TransportRefused('make transports with build_live_transports or build_standin_transports')
        self.provider, self.canonical, self.connect_url, self.live = provider, ENDPOINTS[provider], connect_url, live
        self.still_ok, self.timeout = still_ok, timeout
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
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return self._answer(resp.status, resp.headers, resp)
        except urllib.error.HTTPError as exc:
            return self._answer(exc.code, exc.headers, exc)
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
        return None

    def _answer(self, status, headers, stream):
        try:
            raw = stream.read(MAX_RESPONSE_BYTES + 1)
        except (OSError, socket.timeout, ValueError):
            raw = b''
            status = 0 if not isinstance(status, int) else status
        if len(raw) > MAX_RESPONSE_BYTES:
            return 502, {}, json.dumps({'error': {'message': 'response over the size cap', 'code': 502}}).encode()
        kept = {k: v for k, v in dict(headers or {}).items() if isinstance(k, str) and k.lower() in KEPT_RESPONSE_HEADERS}
        return (status if isinstance(status, int) else 0), kept, raw

    def stats(self):
        with self._lock:
            return {'provider': self.provider, 'live': self.live, 'calls': self.calls, 'refused': self.refused, 'sent': self.sent}


def build_live_transports(gate=None, providers=PROVIDERS, still_ok=None, timeout=120):
    """The transports for a real run. Refuses, before any socket is opened, unless every launch check holds right now. `gate` and
    `still_ok` exist for tests only: nothing in the harness passes them (a test enforces it)."""
    if not isinstance(providers, (list, tuple)) or not providers or any(p not in PROVIDERS for p in providers):
        raise TransportRefused('providers must be a non-empty subset of %s' % (PROVIDERS,))
    checks = (gate or gate_mod.check)()
    if (not isinstance(checks, list) or not checks or not all(isinstance(c, dict) and c.get('ok') is True and isinstance(c.get('name'), str)
                                                              for c in checks)):
        names = [c.get('name', '?') if isinstance(c, dict) else '?' for c in checks if not (isinstance(c, dict) and c.get('ok') is True)] \
            if isinstance(checks, list) else ['gate returned something other than a list of checks']
        raise GateRefused('launch checks failed: %s' % ', '.join(map(str, names)) if names else 'launch checks returned nothing')
    return {p: HttpTransport(p, ENDPOINTS[p], live=True, still_ok=still_ok or gate_mod.go_valid, timeout=timeout, token=_BUILD)
            for p in providers}


def build_standin_transports(urls, timeout=30):
    """Transports to local stand-in servers. `urls` maps provider to an http URL on a loopback address. No gate, because none of
    these can reach a real host; anything else is refused."""
    if not isinstance(urls, dict) or not urls or any(p not in PROVIDERS for p in urls):
        raise TransportRefused('urls must map providers to loopback urls')
    out = {}
    for p, url in urls.items():
        parts = urlsplit(url) if isinstance(url, str) else None
        if parts is None or parts.scheme != 'http' or parts.hostname not in ('127.0.0.1', 'localhost', '::1') or parts.username or parts.password:
            raise TransportRefused('a stand-in url must be plain http on a loopback address')
        out[p] = HttpTransport(p, url, live=False, still_ok=None, timeout=timeout, token=_BUILD)
    return out
