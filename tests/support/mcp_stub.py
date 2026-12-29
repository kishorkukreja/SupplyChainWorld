"""A stdio MCP server for harness tests (stage 1, issue #57). Standard library only, test-only.

It offers the six world tools by name and schema (from harness/pi/bare/world_tools.json) and answers each call with a
fixed text. It is NOT the S01 world; the real world server is issue #101. Its one job is to let Pi call tools so the
runner, the kill test and the config checks run end to end. Each distinct call key (tool plus action_id, or tool plus
arguments) applies its effect once; a repeat returns the first answer and is logged as a duplicate.

Environment: STUB_LOG is a JSONL file; every received call is appended as {"key", "tool", "duplicate"}.
"""
import json
import os
import sys
from pathlib import Path

TOOLS = json.loads((Path(__file__).resolve().parents[2] / 'harness' / 'pi' / 'bare' / 'world_tools.json').read_text())
LOG = os.environ.get('STUB_LOG')
SEEN = {}
if LOG and os.path.exists(LOG):   # a restarted stub remembers what was applied (the real world rebuilds by replay)
    for _line in open(LOG):
        _rec = json.loads(_line)
        SEEN.setdefault(_rec['key'], 'ok: %s done' % _rec['tool'])


def send(obj):
    sys.stdout.write(json.dumps(obj) + '\n')
    sys.stdout.flush()


def call_key(name, args):
    aid = args.get('action_id') if isinstance(args, dict) else None
    return '%s:%s' % (name, aid if aid else json.dumps(args, sort_keys=True))


def handle(msg):
    method, mid = msg.get('method'), msg.get('id')
    if method == 'initialize':
        if os.environ.get('STUB_ENV_DUMP'):
            Path(os.environ['STUB_ENV_DUMP']).write_text(json.dumps(sorted(os.environ)))
        send({'jsonrpc': '2.0', 'id': mid, 'result': {
            'protocolVersion': msg['params'].get('protocolVersion', '2025-06-18'),
            'capabilities': {'tools': {}}, 'serverInfo': {'name': 'scw-stub', 'version': '0'}}})
    elif method == 'tools/list':
        send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': TOOLS}})
    elif method == 'tools/call':
        name, args = msg['params']['name'], msg['params'].get('arguments') or {}
        key = call_key(name, args)
        duplicate = key in SEEN
        SEEN.setdefault(key, 'ok: %s done' % name)
        if LOG:
            with open(LOG, 'a') as f:
                f.write(json.dumps({'key': key, 'tool': name, 'duplicate': duplicate}) + '\n')
        send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': SEEN[key]}], 'isError': False}})
    elif mid is not None:
        send({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found'}})


for line in sys.stdin:
    line = line.strip()
    if line:
        handle(json.loads(line))
