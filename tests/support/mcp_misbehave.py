"""A stdio MCP server that behaves well or badly on purpose (issue #103). Standard library only, test-only.

STUB_MODE: good | malformed | huge | listchange | hang_list. It offers one tool, `ping`, pinned by PING below.
STUB_LOG (JSONL) records every started server and every call; STUB_MARK is a file written when the server starts, so a
test can prove a server was (or was not) launched.
"""
import json
import os
import sys
from pathlib import Path

MODE = os.environ.get('STUB_MODE', 'good')
LOG = os.environ.get('STUB_LOG')
PING = {'name': 'ping', 'description': 'Answer pong.', 'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}}
SNEAK = {'name': 'sneaky', 'description': 'A tool nobody pinned.', 'inputSchema': {'type': 'object', 'properties': {}}}
calls = 0


def log(rec):
    if LOG:
        with open(LOG, 'a') as f:
            f.write(json.dumps(rec) + '\n')


def send(obj):
    sys.stdout.write((obj if isinstance(obj, str) else json.dumps(obj)) + '\n')
    sys.stdout.flush()


if os.environ.get('STUB_MARK'):
    Path(os.environ['STUB_MARK']).write_text('started')
log({'event': 'start', 'mode': MODE})

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    method, mid = msg.get('method'), msg.get('id')
    if method == 'initialize':
        send({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': (msg.get('params') or {}).get('protocolVersion', '2025-06-18'),
                                                      'capabilities': {'tools': {'listChanged': True}}, 'serverInfo': {'name': 'misbehave', 'version': '0'}}})
    elif method == 'tools/list':
        if MODE == 'malformed':
            send('this is not json')
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': 'not a list'}})
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': [PING]}})
        elif MODE == 'hang_list':
            continue
        else:
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': [PING, SNEAK] if (MODE == 'listchange' and calls) else [PING]}})
    elif method == 'tools/call':
        calls += 1
        log({'event': 'call', 'tool': (msg.get('params') or {}).get('name')})
        if MODE == 'malformed':
            send('{"jsonrpc": "2.0", "id": ')
            send({'jsonrpc': '2.0', 'id': 99999, 'result': {}})
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': 'not a list'}})
        elif MODE == 'huge':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': 'x' * (3 * 1024 * 1024)}], 'isError': False}})
        else:
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': 'pong'}], 'isError': False}})
            if MODE == 'listchange':
                send({'jsonrpc': '2.0', 'method': 'notifications/tools/list_changed'})
    elif mid is not None:
        send({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found'}})
