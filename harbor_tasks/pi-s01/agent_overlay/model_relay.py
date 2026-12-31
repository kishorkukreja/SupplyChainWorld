"""Loopback TCP listener that pipes each connection to the model socket mounted from the host. Pi talks plain HTTP to
127.0.0.1:PORT; the other end of the pipe is the host's model service, which holds the keys and the spend guard.
The container has no network: this socket is the only route out, and it leads to one place."""
import socket
import threading

MODEL_SOCK = '/run/scw-host/model.sock'


def _pipe(a, b):
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    for s, how in ((b, socket.SHUT_WR), (a, socket.SHUT_RD)):
        try:
            s.shutdown(how)
        except OSError:
            pass


def _serve_one(client):
    upstream = socket.socket(socket.AF_UNIX)
    try:
        upstream.connect(MODEL_SOCK)
    except OSError:
        client.close()
        return
    t = threading.Thread(target=_pipe, args=(upstream, client), daemon=True)
    t.start()
    _pipe(client, upstream)
    t.join(5)
    client.close()
    upstream.close()


def start(port):
    """Listen on 127.0.0.1:port in a daemon thread. Returns the listening socket."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(('127.0.0.1', port))
    srv.listen(16)

    def loop():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=_serve_one, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return srv
