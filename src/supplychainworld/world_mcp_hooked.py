"""The S01 world served over MCP with the stage 3 hooks and permissions (issue #76), beside `world_mcp_checked` (untouched).

Everything is a switch and off by default; with everything off this server answers exactly as `world_mcp_checked`.
* `--granted all|read_commit|read_only`: tools whose authority is not granted are not listed, and a call to one gets a typed
  refusal and changes nothing. Pi is also told not to declare them (`--exclude-tools`, built into Pi), so this is the second layer.
* `--hooks-after on`: one line per call that reached the world is written to `hook_events.jsonl`. `--hooks-day-end on`: one summary
  line when a day closes. Both only write a file; replies are unchanged. The file is rebuilt from the journal at start-up, so a
  server killed between the journal and the file writes the same lines again.
* `--hooks-error on`: a read that raises is tried once more; an action that raises stops the server (see `harness_hooks`).
"""
import argparse
import json
import sys

from . import harness_hooks as hh
from . import harness_precheck as hp
from . import world_mcp_checked as checked
from . import world_mcp_v8 as v8


class HookedWorldSession(checked.CheckedWorldSession):
    def __init__(self, fixture, out_dir=None, *, granted='all', hooks_after=False, hooks_day_end=False, hooks_error=False,
                 hooks_before=False, retries=hp.DEFAULT_LIMIT, domain_tools=False):
        # set first: the journal is replayed inside the parent's constructor and `_apply` reads these
        self.granted_mode = granted
        hh.granted_authorities(granted)
        self.granted_set = set(hh.granted_authorities(granted))
        self.hooks_after, self.hooks_day_end, self.hooks_error = bool(hooks_after), bool(hooks_day_end), bool(hooks_error)
        self._hook_events, self._day_calls, self._n_calls = [], [], 0
        self._hook_file = hh.HookFile(out_dir) if (hooks_after or hooks_day_end or hooks_error) else None
        self._live = False
        self.halted = False
        self.permission_refusals = 0
        self._dir = out_dir
        super().__init__(fixture, out_dir, hooks_before=hooks_before, retries=retries, domain_tools=domain_tools)
        if self._hook_file is not None:
            self._hook_file.rewrite(self._hook_events)       # the file is a function of the journal, whatever a crash left in it
        self._live = True

    def _day_now(self):
        try:
            return self._runner.view()['state']['day']
        except (KeyError, TypeError):
            return None

    def _apply(self, tool, arguments):
        before = self._day_now()
        text = super()._apply(tool, arguments)
        if self.hooks_after or self.hooks_day_end:
            view = self._runner.view()
            ev = hh.after_event(self._n_calls, tool, arguments, text, before, view)
            self._n_calls += 1
            self._day_calls.append(ev)
            if self.hooks_after:
                self._emit(ev)
            if self.hooks_day_end and tool == 'advance_day' and ev['accepted'] and ev['day_after'] != before:
                self._emit(hh.day_end_event(self._n_calls, before, self._day_calls, view))
                self._day_calls = []
        return text

    def _emit(self, ev):
        self._hook_events.append(ev)
        if self._live and self._hook_file is not None:
            self._hook_file.append(ev)

    def call(self, tool, arguments):
        if self.halted:
            return json.dumps({'accepted': False, 'refused_by': 'error_hook', 'reason': hh.ERROR_REPLY_HALT}, sort_keys=True)
        if not hh.is_granted(tool, self.granted_mode):
            self.permission_refusals += 1
            hh.append_refusal(self._dir, tool, self.granted_mode)
            return hh.refusal(tool, self.granted_mode)
        if not self.hooks_error:
            return super().call(tool, arguments)
        try:
            return super().call(tool, arguments)
        except Exception as exc:          # noqa: BLE001 - the error hook's whole job is to catch what the world raised
            reads = hh.authority_of(tool) == 'read'
            self._emit(hh.error_event(self._n_calls, tool, exc, 'retry_once' if reads else 'halted'))
            if reads:
                try:
                    return super().call(tool, arguments)
                except Exception as exc2:  # noqa: BLE001
                    self._emit(hh.error_event(self._n_calls, tool, exc2, 'halted'))
                    self.halted = True
                    return json.dumps({'accepted': False, 'refused_by': 'error_hook', 'reason': hh.ERROR_REPLY_RETRY}, sort_keys=True)
            self.halted = True
            return json.dumps({'accepted': False, 'refused_by': 'error_hook', 'reason': hh.ERROR_REPLY_HALT}, sort_keys=True)


def listed_tools(session, tool_set):
    return [t for t in checked.tools_for(tool_set, session.domain_tools) if hh.is_granted(t['name'], session.granted_mode)]


def serve(session, tool_set='v0.8', stdin=None, stdout=None):
    """The JSON-RPC loop of `world_mcp_checked`, listing only granted tools. A known tool that is not granted still gets the typed
    refusal, so a client that ignores the list learns why."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    tools = listed_tools(session, tool_set)
    known = {t['name'] for t in checked.tools_for(tool_set, session.domain_tools)}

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
                'capabilities': {'tools': {}}, 'serverInfo': {'name': 'scw-world-hooked', 'version': '0'}}})
        elif method == 'tools/list':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': tools}})
        elif method == 'tools/call':
            params = msg.get('params') or {}
            name = params.get('name')
            if name not in known:
                send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': json.dumps(
                    {'accepted': False, 'reason': 'unknown tool'})}], 'isError': True}})
                continue
            args = params.get('arguments') or {}
            text = session.call(name, args if isinstance(args, dict) else {})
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
    ap.add_argument('--domain-tools', choices=('off', 'calculators'), default='off')
    ap.add_argument('--granted', choices=tuple(hh.MODES), default='all')
    for flag in ('--hooks-after', '--hooks-day-end', '--hooks-error'):
        ap.add_argument(flag, choices=('off', 'on'), default='off')
    a = ap.parse_args(argv)
    session = HookedWorldSession(v8.fixture_by_id(a.fixture), a.dir, granted=a.granted, hooks_after=a.hooks_after == 'on',
                                 hooks_day_end=a.hooks_day_end == 'on', hooks_error=a.hooks_error == 'on',
                                 hooks_before=a.hooks_before == 'on', retries=int(a.retries), domain_tools=a.domain_tools == 'calculators')
    serve(session, a.tool_set)


if __name__ == '__main__':
    main()
