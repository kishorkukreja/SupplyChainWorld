"""The S01 world served over MCP with the stage 3 harness parts (issue #59), beside `world_mcp_v8` (untouched).

Both parts are switches and off by default; with both off this server is `world_mcp_v8`.
* `--hooks-before on`: every action call is checked by `harness_precheck` against the visible view BEFORE it reaches the world. A
  blocked call changes nothing, never reaches the world's runner (so it is not an attempt and not in the transcript the checker reads)
  and is written to `blocked_attempts.jsonl`, counted apart from the checker's invalid actions. A repeat of an `action_id` that the
  world already knows is passed to the world untouched, so the world's idempotent answer is never replaced by a block.
* `--domain-tools calculators`: the level 0 calculators of `harness_domain` are listed after the world tools and answer from the
  visible view. They are read-only, take no step, write nothing to the world's record and do not count toward its daily call limit.

Reads of the view use the runner's `view()`, which is what the agent can read through `read_state`; nothing hidden is passed on.
"""
import argparse
import json
import sys

from . import harness_domain as hd
from . import harness_whatif as hw
from . import harness_precheck as hp
from . import world_mcp_v8 as v8
from .agent_runner_v8 import ID_TOOLS


class CheckedWorldSession(v8.WorldSessionV8):
    def __init__(self, fixture, out_dir=None, *, hooks_before=False, retries=hp.DEFAULT_LIMIT, domain_tools=False):
        super().__init__(fixture, out_dir)
        self.domain_tools = ('calculators' if domain_tools is True else domain_tools) if domain_tools else False    # False, or the mode that is on
        self.domain_mode = self.domain_tools or 'off'
        self.blocked = hp.BlockedLog(out_dir, retries) if hooks_before and out_dir else None
        if hooks_before and not out_dir:
            raise ValueError('hooks_before needs an output directory for the blocked-attempts file')

    def call(self, tool, arguments):
        if self.domain_tools and tool in hw.calculator_names(self.domain_mode):
            return self._calculate(tool, arguments)
        if self.blocked is not None and tool in hp.ACTION_TOOLS and isinstance(arguments, dict) and not self._finished():
            aid = arguments.get('action_id')
            known = isinstance(aid, str) and aid in self._ids
            if not known:
                verdict, block, n = self.blocked.decide(self._runner.view(), tool, arguments)
                if verdict == 'block':
                    return json.dumps({'accepted': False, 'blocked_by': 'precheck', 'rule': block.rule, 'reason': block.reason,
                                       'times_blocked_today': n, 'note': 'this call was not sent to the world and changed nothing'},
                                      sort_keys=True)
        return super().call(tool, arguments)

    def _calculate(self, tool, arguments):
        try:
            if tool in hw.TOOL_NAMES:
                data = hw.run(arguments, self._runner.view())
            else:
                data = hd.run_calculator(tool, arguments, self._runner.view())
        except hd.DomainError as exc:
            return json.dumps({'accepted': False, 'reason': str(exc)}, sort_keys=True)
        except Exception:           # noqa: BLE001 - a calculator must never take the world server down
            return json.dumps({'accepted': False, 'reason': 'the arguments cannot be used'})
        return json.dumps({'accepted': True, 'data': data}, sort_keys=True)


def tools_for(tool_set, domain_tools):
    tools = v8.load_tools(tool_set)
    return tools + hw.calculator_tools(domain_tools) if domain_tools else tools


def serve(session, tool_set='v0.8', stdin=None, stdout=None):
    """The JSON-RPC loop of world_mcp_v8, with the calculator tools added to the list when the session has them."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    tools = tools_for(tool_set, session.domain_tools)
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
                'capabilities': {'tools': {}}, 'serverInfo': {'name': 'scw-world-checked', 'version': '0'}}})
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
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--dir', required=True)
    ap.add_argument('--tool-set', choices=('v0.7', 'v0.8', 'v0.8_described'), default='v0.8')
    ap.add_argument('--hooks-before', choices=('off', 'on'), default='off')
    ap.add_argument('--retries', choices=('0', '1', '2'), default=str(hp.DEFAULT_LIMIT))
    ap.add_argument('--domain-tools', choices=('off', 'calculators', 'calculators_whatif'), default='off')
    a = ap.parse_args(argv)
    session = CheckedWorldSession(v8.fixture_by_id(a.fixture), a.dir, hooks_before=a.hooks_before == 'on', retries=int(a.retries),
                                  domain_tools=a.domain_tools if a.domain_tools != 'off' else False)
    serve(session, a.tool_set)


if __name__ == '__main__':
    main()
