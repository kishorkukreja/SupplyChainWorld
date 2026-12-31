#!/usr/bin/env python3
"""Stdio MCP server for Pi that is only a pipe to the root world daemon's unix socket. It holds no world code."""
import socket
import sys
import threading

SOCK = '/run/scw/mcp.sock'


def pump_in(sock):
    try:
        for line in sys.stdin.buffer:
            sock.sendall(line)
    except OSError:
        pass
    try:
        sock.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def main():
    sock = socket.socket(socket.AF_UNIX)
    sock.connect(SOCK)
    threading.Thread(target=pump_in, args=(sock,), daemon=True).start()
    while True:
        data = sock.recv(65536)
        if not data:
            break
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
