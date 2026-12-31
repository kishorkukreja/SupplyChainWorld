"""Root-only world daemon for the Pi-in-Harbor task.

Serves the existing `world_mcp_checked` MCP loop (the same code the host harness uses) on a unix socket, one shared session, so
the world survives a Pi restart and a second connection sees the same episode. The hidden scenario and the world code never leave
this root process. The world's own record (`episode.json`, plus the journal) is written to /opt/scw/out after every call.
Also writes /run/scw/first_prompt.txt: the first observation, which is exactly what the agent may see.
"""
import json
import os
import socketserver
import sys
import threading

sys.path.insert(0, '/opt/scw/src')
from supplychainworld import world_mcp_checked as wc  # noqa: E402
from supplychainworld import world_mcp_v8 as v8  # noqa: E402

OPTS = json.load(open('/opt/scw/options.json'))
SOCK = '/run/scw/mcp.sock'
LOCK = threading.Lock()


class Locked:
    """The shared session behind a lock, so two connections can never interleave inside one call."""

    def __init__(self, session):
        self._s = session
        self.domain_tools = session.domain_tools

    def call(self, tool, arguments):
        with LOCK:
            return self._s.call(tool, arguments)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        r = self.connection.makefile('r', encoding='utf-8', newline='\n')
        w = self.connection.makefile('w', encoding='utf-8', newline='\n')
        try:
            wc.serve(SESSION, OPTS['tool_set'], r, w)
        except (OSError, ValueError):
            pass


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


if __name__ == '__main__':
    fixture = v8.fixture_by_id(OPTS['fixture_id'])
    inner = wc.CheckedWorldSession(fixture, '/opt/scw/out', hooks_before=OPTS['hooks_before'], retries=OPTS['retries'],
                                   domain_tools=OPTS['domain_tools'])
    SESSION = Locked(inner)
    with open('/run/scw/first_prompt.txt', 'w') as fh:
        fh.write('The plant is open. First observation:\n' + json.dumps(inner.initial_observation()))
    os.chmod('/run/scw/first_prompt.txt', 0o644)
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    srv = Server(SOCK, Handler)
    os.chmod(SOCK, 0o666)
    srv.serve_forever()
