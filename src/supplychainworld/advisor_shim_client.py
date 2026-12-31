"""The one network call the advisor makes: a chat request to the host's model shim, with the token the host gave.

Kept out of `harness_advisor.py` on purpose: no `harness_*` module may import a network library (a test enforces it), so the advisor's
logic is pure and this small client sits beside the world server that uses it. It holds no key of its own.
"""
import json
import urllib.error
import urllib.request

from .harness_advisor import AdvisorError


class ShimAdvisor:
    """Calls an OpenAI-style chat endpoint (the model shim) with the token the host gave. It holds no key of its own."""

    def __init__(self, base_url, token, *, timeout=60, opener=None):
        self.base_url, self.token, self.timeout = base_url.rstrip('/'), token, timeout
        self._open = opener or urllib.request.urlopen

    def __call__(self, request):
        data = json.dumps(request).encode()
        req = urllib.request.Request(self.base_url + '/chat/completions', data=data, method='POST',
                                     headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token})
        try:
            with self._open(req, timeout=self.timeout) as r:
                body = json.loads(r.read().decode())
        except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
            raise AdvisorError('the advisor could not be reached (%s)' % type(exc).__name__) from None
        try:
            return body['choices'][0]['message']['content'], dict(body.get('usage') or {})
        except (KeyError, IndexError, TypeError):
            raise AdvisorError('the advisor reply could not be read') from None
