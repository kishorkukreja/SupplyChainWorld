"""A local stand-in for a model provider's HTTP endpoint (issue #119 follow-up). Loopback only; it never contacts anything.

`ProviderStandin(edge)` serves POSTs and answers with `edge(request) -> (status, headers, body_bytes)`, the same shape the shim's
transports use, so a scripted model (tests/support/bare_dry_run.scripted_edge) can sit behind a real HTTP connection. It records
what it was sent (path, header names and values, body) so a test can assert what left the transport. `mode` makes it misbehave:
'redirect' answers 302 to another loopback port, 'oversize' answers with more bytes than the cap, 'hang' never answers.
"""
import http.server
import json
import threading
import time


class ProviderStandin:
    def __init__(self, edge=None, mode='normal', redirect_to=None, oversize=0):
        self.edge = edge or (lambda req: (200, {'Content-Type': 'application/json'}, b'{"ok": true}'))
        self.mode, self.redirect_to, self.oversize = mode, redirect_to, oversize
        self.seen = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):          # quiet
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                outer.seen.append({'path': self.path, 'headers': dict(self.headers.items()), 'body': body})
                if outer.mode == 'hang':
                    time.sleep(5)
                    return
                if outer.mode == 'trickle':
                    self.send_response(200)
                    self.send_header('Content-Length', '4000000')
                    self.end_headers()
                    try:
                        for _ in range(60):
                            self.wfile.write(b'x')
                            self.wfile.flush()
                            time.sleep(0.2)
                    except OSError:
                        pass
                    return
                if outer.mode == 'redirect':
                    self.send_response(302)
                    self.send_header('Location', outer.redirect_to)
                    self.end_headers()
                    return
                if outer.mode == 'oversize':
                    self.send_response(200)
                    self.send_header('Content-Length', str(outer.oversize))
                    self.end_headers()
                    try:
                        self.wfile.write(b'x' * outer.oversize)
                    except OSError:
                        pass
                    return
                status, headers, raw = outer.edge({'url': self.path, 'headers': dict(self.headers.items()), 'body': body})
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self):
        return 'http://127.0.0.1:%d/v1/chat' % self.server.server_address[1]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
