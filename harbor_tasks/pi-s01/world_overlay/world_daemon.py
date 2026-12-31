"""Root-only world daemon for the Pi-in-Harbor task.

Runs the world server the profile asks for (the same module and arguments the host harness would start; they are baked into
options.json by the build script) as one child process, and bridges the unix socket /run/scw/mcp.sock to its stdin and stdout.
One child for the whole episode, so the world survives a Pi restart and a later connection sees the same episode. The hidden
scenario and the world code never leave this root process. The world server writes its own record (`episode.json`, plus the
journal) into /opt/scw/out after every call.
"""
import json
import os
import socketserver
import subprocess
import sys
import threading

OPTS = json.load(open('/opt/scw/options.json'))
SOCK = '/run/scw/mcp.sock'
LOCK = threading.Lock()
CONN = {'w': None}
PROC = None


def pump_child_output():
    """Everything the world server prints goes to the connection that is open now (none open: dropped, the record is in out/)."""
    for line in PROC.stdout:
        with LOCK:
            w = CONN['w']
            if w is not None:
                try:
                    w.write(line)
                    w.flush()
                except (OSError, ValueError):
                    CONN['w'] = None


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        r = self.connection.makefile('r', encoding='utf-8', newline='\n')
        w = self.connection.makefile('w', encoding='utf-8', newline='\n')
        with LOCK:
            CONN['w'] = w
        try:
            for line in r:
                with LOCK:
                    PROC.stdin.write(line if line.endswith('\n') else line + '\n')
                    PROC.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            with LOCK:
                if CONN['w'] is w:
                    CONN['w'] = None


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


if __name__ == '__main__':
    env = dict(os.environ, PYTHONPATH='/opt/scw/src')
    PROC = subprocess.Popen([sys.executable] + OPTS['server_args'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            encoding='utf-8', cwd='/opt/scw', env=env)
    threading.Thread(target=pump_child_output, daemon=True).start()
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    srv = Server(SOCK, Handler)
    os.chmod(SOCK, 0o666)
    srv.serve_forever()
