"""The S01 world served over MCP with the v0.8 tool contract: an optional action_id on every action tool (issue #108).

Beside `world_mcp_v7` (untouched). Same world kernel, same run record, same journal rebuild. What is new:
* `commit_recovery`, `release_production` and `advance_day` take an optional `action_id`. A repeat of the SAME call (same
  tool, same arguments, same id) returns the FIRST answer and changes nothing. The same id on a DIFFERENT call is refused,
  changes nothing and is not recorded as an attempt. A call without an id is handled exactly as in v0.7.
* Repeats never reach the runner, so the transcript holds each keyed call once and the checker and v0.7 replay accept it.
* Which tool list and prompt the model sees is the harness's `tool_set` switch (v0.7 text or v0.8 text); the dynamics are
  the same either way.

All numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json
import os
import sys
from pathlib import Path

from . import world_mcp_v7 as v7
from .agent_runner_v8 import ID_TOOLS, ObservableRunnerV8
from .dynamic_demo_v7 import factory

JOURNAL, EPISODE = v7.JOURNAL, v7.EPISODE
REFUSED_ID = 'action_id already used for a different call'
fixture_by_id = v7.fixture_by_id


def split_action_id(tool, arguments):
    call = {'tool': tool, 'arguments': arguments}
    if tool in ID_TOOLS and isinstance(arguments, dict) and 'action_id' in arguments:
        args = dict(arguments)
        call = {'tool': tool, 'arguments': args, 'action_id': args.pop('action_id')}
    return call


class WorldSessionV8(v7.WorldSession):
    def __init__(self, fixture, out_dir=None):
        self._ids = {}                       # action_id -> (tool, arguments without the id, first reply text)
        self.conflicts = 0
        self.fixture, self.out_dir = fixture, Path(out_dir) if out_dir else None
        self._sink = []
        self._runner = ObservableRunnerV8(factory(fixture, self._sink)(), granted=getattr(self, '_granted_for_runner', ('read', 'commit', 'advance')))   # a subclass may grant less (issue #76)
        r = self._runner
        r._world.reset()
        r._reset_log()
        r._cursor = 0
        r._initial = {'view': r.view(), 'events': r._new_events()}
        r._status = 'running'
        self._pending = r._observe()
        self._first = json.loads(json.dumps(self._pending))
        self._first_answers = {}
        self.duplicates = 0
        if self.out_dir:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            journal = self.out_dir / JOURNAL
            if journal.exists():
                for line in journal.read_text().splitlines():
                    if line.strip():
                        rec = json.loads(line)
                        self._apply(rec['tool'], rec['arguments'])
            self._write_episode()

    def _apply(self, tool, arguments):
        r = self._runner
        call = split_action_id(tool, arguments)
        rec = r.attempt(call, _observation=self._pending)
        self._pending = r._observe()
        if r._world.snapshot()['phase'] == 'complete':
            r._status = 'complete'
        reply = {'accepted': rec['accepted'], 'reason': rec['reason']}
        data = rec['result'].get('data') if isinstance(rec['result'], dict) else None
        if data is not None:
            reply['data'] = data
        reply['observation'] = self._pending
        text = json.dumps(reply, sort_keys=True)
        aid = call.get('action_id')
        if isinstance(aid, str) and aid and aid not in self._ids:
            self._ids[aid] = (tool, call['arguments'], text)
        return text

    def call(self, tool, arguments):
        try:
            json.dumps(arguments)
        except (TypeError, ValueError):
            arguments = {'unserializable': repr(arguments)}
        split = split_action_id(tool, arguments) if tool in ID_TOOLS else {}
        aid = split.get('action_id')
        if isinstance(aid, str) and aid in self._ids:
            first_tool, first_args, first_text = self._ids[aid]
            if first_tool == tool and first_args == split['arguments']:
                self.duplicates += 1
                return first_text
            self.conflicts += 1
            return json.dumps({'accepted': False, 'reason': REFUSED_ID})
        if self._finished():
            return json.dumps({'accepted': False, 'reason': 'the episode is over; no more calls are taken'})
        text = self._apply(tool, arguments)
        if self.out_dir:
            with open(self.out_dir / JOURNAL, 'a') as f:
                f.write(json.dumps({'tool': tool, 'arguments': arguments}, sort_keys=True) + '\n')
                f.flush()
                os.fsync(f.fileno())
            self._write_episode()
        return text


def load_tools(tool_set):
    name = {'v0.7': 'world_tools.json', 'v0.8': 'world_tools_v8.json', 'v0.8_described': 'world_tools_v8d.json'}[tool_set]
    return json.loads((Path(__file__).resolve().parents[2] / 'harness' / 'pi' / 'bare' / name).read_text())


def serve(session, tool_set='v0.8', stdin=None, stdout=None):
    """The same JSON-RPC loop as world_mcp_v7.serve, with the tool list chosen by tool_set."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    tools = load_tools(tool_set)
    known = {t['name'] for t in tools}

    def send(obj):
        stdout.write(json.dumps(obj) + '\n')
        stdout.flush()

    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            method, mid = msg.get('method'), msg.get('id')
        except (ValueError, AttributeError):
            continue
        if method == 'initialize':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {
                'protocolVersion': (msg.get('params') or {}).get('protocolVersion', '2025-06-18'),
                'capabilities': {'tools': {}}, 'serverInfo': {'name': 'scw-world-v8', 'version': '0'}}})
        elif method == 'tools/list':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': tools}})
        elif method == 'tools/call':
            params = msg.get('params') or {}
            name = params.get('name')
            if name not in known:
                send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': json.dumps(
                    {'accepted': False, 'reason': 'unknown tool'})}], 'isError': True}})
                continue
            text = session.call(name, params.get('arguments') or {})
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': text}], 'isError': False}})
        elif method == 'ping':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {}})
        elif mid is not None:
            send({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found'}})


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--dir', required=True)
    ap.add_argument('--tool-set', choices=('v0.7', 'v0.8', 'v0.8_described'), default='v0.8')
    a = ap.parse_args(argv)
    serve(WorldSessionV8(fixture_by_id(a.fixture), a.dir), a.tool_set)


if __name__ == '__main__':
    main()
