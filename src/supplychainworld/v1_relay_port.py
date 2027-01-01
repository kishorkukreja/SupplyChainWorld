"""The manager's own connection to the world inside a sealed container: line-delimited JSON-RPC over the root world daemon's unix socket.

It offers the one method `TurnLoop`'s `SessionPort` needs from a session, `call(tool, arguments) -> JSON text`, so the same loop runs
in a container (world behind this relay) and on the host (world in process). It holds no world code. The daemon keeps one world for the
whole episode, so a restarted manager sees the same game."""
import json
import socket
import threading

SOCKET = '/run/scw/mcp.sock'


class RelayError(Exception):
    """The world could not be reached or answered something unreadable."""


class RelaySession:
    def __init__(self, path=SOCKET, timeout=120):
        self.path, self.timeout = path, timeout
        self._sock = self._file = None
        self._next = 0
        self._lock = threading.Lock()

    def _open(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(self.timeout)
        try:
            s.connect(self.path)
        except OSError as exc:
            s.close()
            raise RelayError('the world socket cannot be opened (%s)' % type(exc).__name__) from None
        self._sock, self._file = s, s.makefile('rw', encoding='utf-8', newline='\n')
        self._rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'scw-v1-manager', 'version': '0'}})

    def _rpc(self, method, params):
        self._next += 1
        mid = self._next
        try:
            self._file.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'method': method, 'params': params}) + '\n')
            self._file.flush()
            while True:
                line = self._file.readline()
                if not line:
                    raise RelayError('the world closed the connection')
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue                      # a stray line is not an answer
                if isinstance(msg, dict) and msg.get('id') == mid:
                    return msg
        except (OSError, ValueError) as exc:
            raise RelayError('the world did not answer (%s)' % type(exc).__name__) from None

    def call(self, tool, arguments):
        with self._lock:
            if self._sock is None:
                self._open()
            msg = self._rpc('tools/call', {'name': tool, 'arguments': arguments or {}})
        try:
            return msg['result']['content'][0]['text']
        except (KeyError, IndexError, TypeError):
            raise RelayError('the world answer could not be read') from None

    def close(self):
        with self._lock:
            for c in (self._file, self._sock):
                try:
                    c and c.close()
                except OSError:
                    pass
            self._sock = self._file = None
