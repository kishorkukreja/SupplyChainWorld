"""The propose-only world server for the next harness version (spec docs/harness-next-version-spec.md, 4.2).

This is the ONLY world server the model's Pi process starts in v1. It offers three read tools and one write-less tool, `propose_move`. It has no
tool that changes the world: `commit_recovery`, `release_production` and `advance_day` do not exist here, so the model cannot call them (layer 1
of section 3.1). The world itself lives in the manager's process. This server is a thin relay: it forwards a read to the manager over a loopback
connection and hands the manager a proposal, and it holds no world, no hidden data and no key.

`propose_move` takes the closed argument form of `v1_moves`. The FIRST proposal in a turn is kept; a later one in the same turn is told a
move was already proposed and is dropped. Nothing is played here: the manager parses, checks and plays.

`BridgeServer` is the manager's end: a loopback TCP server with a one-run token, a read whitelist (three read tools) and an `Inbox` for the
proposal. Any other operation or tool is refused. Network code lives here and not in a `harness_*` module (a CI test keeps `harness_*` clean).
All business numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json
import os
import socket
import socketserver
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
READ_TOOLS = ('read_state', 'read_recovery_offers', 'read_scorecard')
PROPOSE = 'propose_move'
MAX_LINE = 65536
PROPOSE_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['move'],
                  'properties': {'move': {'type': 'string', 'enum': ['buy', 'release', 'end_day', 'pass', 'confirm', 'plan'],
                                          'description': 'buy: recovery purchase; release: schedule production today; end_day: close today; pass: nothing to do for this decision; confirm: answer a preview; plan: only when the message asks for a plan, with text'},
                                 'choice': {'type': 'string', 'enum': ['expedite', 'alternate'], 'description': 'for buy only'},
                                 'quantity': {'type': 'integer', 'description': 'units, a whole number from 1 up, for buy and release only'},
                                 'text': {'type': 'string', 'description': 'the plan, for plan only, about 120 words (a longer plan is cut)'},
                                 'reason': {'type': 'string', 'description': 'optional one short line for the record (about 200 characters, longer is cut); it is not sent anywhere else'}}}
PROPOSE_DESCRIPTION = ('Propose ONE move for this turn. You do not play: the manager checks your move against the plant rules and plays it, and the turn ends '
                       'when you propose. The legal moves this turn are named in the message. Examples: {"move": "buy", "choice": "alternate", "quantity": 4}, '
                       '{"move": "release", "quantity": 2}, {"move": "end_day"}, {"move": "pass"}.')

INTRO = ('You run a small plant\'s supply recovery and production for a fixed number of simulated days. HOW YOU PLAY: you do not call the actions yourself. '
         'You are asked ONE decision at a time, in a message that names the decision, the facts it needs and the legal moves. Answer by calling propose_move exactly once; '
         'the manager checks your move against the plant rules and plays it, then asks the next decision. You may first read the plant with read_state, read_recovery_offers '
         'and (once the episode is complete) read_scorecard. Do not reply in prose. If a message says a move was not accepted, it tells you why; propose a different move. '
         'Time moves only when your end_day move is played. Use only what you are shown. Do what you judge best for the plant, weighing recovery spend, late-delivery '
         'penalties, order priority and supply risk.\n\n'
         'In the rules below the plant\'s own actions are named commit_recovery (your buy move), release_production (your release move) and advance_day (your end_day move). '
         'You cannot call those names; you propose the move and the manager calls them.\n\n')


def system_prompt():
    text = (ROOT / 'harness' / 'pi' / 'bare' / 'system_prompt_v9.txt').read_text(encoding='utf-8')
    return INTRO + text[text.index('Every rule the plant enforces'):]


def proposer_tools():
    tools = {t['name']: t for t in json.loads((ROOT / 'harness' / 'pi' / 'bare' / 'world_tools_v9.json').read_text(encoding='utf-8'))}
    return [tools[n] for n in READ_TOOLS] + [{'name': PROPOSE, 'description': PROPOSE_DESCRIPTION, 'inputSchema': PROPOSE_SCHEMA}]


class Inbox:
    """The proposal of the current turn. The first proposal wins; the manager opens a turn and takes the result."""

    def __init__(self):
        self._lock = threading.Lock()
        self._args, self._open, self.refused_ops = None, False, 0
        self.proposals_seen = 0
        self.on_proposal = None         # called once, outside the lock, when a turn's first proposal arrives (the manager ends the turn with it)

    def open_turn(self):
        with self._lock:
            self._args, self._open = None, True
            self.proposals_seen = 0

    def propose(self, arguments):
        with self._lock:
            self.proposals_seen += 1
            if not self._open:
                return {'received': False, 'note': 'no turn is open; nothing was proposed'}
            if self._args is not None:
                return {'received': False, 'note': 'a move was already proposed this turn; only the first counts'}
            self._args = {'value': arguments}
        if self.on_proposal is not None:
            try:
                self.on_proposal()
            except Exception:       # a failing callback must not lose the proposal; the manager's own stop check is the fallback
                pass
        return {'received': True, 'note': 'received; the manager will check and play it, and this turn is finished'}

    def has_proposal(self):
        with self._lock:
            return self._args is not None

    def take(self):
        """(has_proposal, arguments) and the turn is closed."""
        with self._lock:
            got, self._open = self._args, False
            self._args = None
            return (got is not None), (got or {}).get('value')


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        srv = self.server.owner
        for raw in self.rfile:
            if len(raw) > MAX_LINE:
                reply = {'error': 'line too long'}
            else:
                reply = srv.dispatch(raw)
            self.wfile.write((json.dumps(reply) + '\n').encode('utf-8'))
            self.wfile.flush()


class BridgeServer:
    """The manager's end of the relay. `world` has `play(tool, arguments) -> dict` (only the three read tools are ever passed to it from here)."""

    def __init__(self, world, inbox, token):
        self.world, self.inbox, self.token = world, inbox, token
        self.lock = threading.Lock()
        self.reads, self.refused = 0, 0
        self._srv = socketserver.ThreadingTCPServer(('127.0.0.1', 0), _Handler)
        self._srv.daemon_threads = True
        self._srv.owner = self
        self.address = '127.0.0.1:%d' % self._srv.server_address[1]
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    def close(self):
        self._srv.shutdown()
        self._srv.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def dispatch(self, raw):
        try:
            msg = json.loads(raw)
        except (ValueError, RecursionError):
            self.refused += 1
            return {'error': 'not JSON'}
        if not isinstance(msg, dict) or msg.get('token') != self.token:
            self.refused += 1
            return {'error': 'refused'}
        op, args = msg.get('op'), msg.get('arguments')
        args = args if isinstance(args, dict) else {}
        if op == 'read' and msg.get('tool') in READ_TOOLS:
            with self.lock:
                self.reads += 1
                reply = self.world.play(msg['tool'], args)
            return {'text': json.dumps(reply, sort_keys=True)}
        if op == 'propose':
            return {'text': json.dumps(self.inbox.propose(msg.get('arguments')), sort_keys=True)}
        self.refused += 1
        return {'error': 'refused'}


# ---- the MCP server Pi starts
def _ask(addr, token, op, tool, arguments):
    host, port = addr.rsplit(':', 1)
    try:
        with socket.create_connection((host, int(port)), timeout=30) as s:
            s.sendall((json.dumps({'token': token, 'op': op, 'tool': tool, 'arguments': arguments}) + '\n').encode('utf-8'))
            line = s.makefile('rb').readline()
        return json.loads(line).get('text') or json.dumps({'accepted': False, 'reason': 'the manager refused this call'})
    except (OSError, ValueError):
        return json.dumps({'accepted': False, 'reason': 'the manager could not be reached'})


HOLD_ENV = 'SCW_HOLD_PROPOSE_SECONDS'


def serve(call, stdin=None, stdout=None, hold_propose=0.0):
    """The JSON-RPC loop of the other world servers, with this tool list. `call(op, tool, arguments) -> text`.

    `hold_propose` (seconds): when a proposal is received, the answer to Pi is held back that long (or until Pi cancels the call or the input closes). Pi sends its
    next model request only after the tool answers, so while the answer is held no request can follow the proposal; the manager aborts the turn the moment the proposal
    arrives. Without the hold, Pi can send one more request (whole conversation again, billed) before the abort lands, which happened in about 1 turn in 8 on a loaded machine.
    """
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    tools = proposer_tools()
    known = {t['name'] for t in tools}
    out_lock, held, done = threading.Lock(), {}, threading.Event()

    def send(obj):
        with out_lock:
            stdout.write(json.dumps(obj) + '\n')
            stdout.flush()

    def release(mid):
        obj = held.pop(mid, None)
        if obj is not None and not done.is_set():
            send(obj)
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            method, mid = msg.get('method'), msg.get('id')
        except (ValueError, AttributeError, RecursionError):
            continue
        if method == 'initialize':
            params = msg.get('params') if isinstance(msg.get('params'), dict) else {}
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': params.get('protocolVersion', '2025-06-18'),
                                                          'capabilities': {'tools': {}}, 'serverInfo': {'name': 'scw-world-proposer', 'version': '0'}}})
        elif method == 'tools/list':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': tools}})
        elif method == 'tools/call':
            params = msg.get('params') if isinstance(msg.get('params'), dict) else {}
            name = params.get('name')
            if not isinstance(name, str) or name not in known:
                send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': json.dumps(
                    {'accepted': False, 'reason': 'unknown tool'})}], 'isError': True}})
                continue
            args = params.get('arguments')
            text = call('propose' if name == PROPOSE else 'read', name, args if name == PROPOSE else (args if isinstance(args, dict) else {}))
            reply = {'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': text}], 'isError': False}}
            if hold_propose and name == PROPOSE and '"received": true' in text:
                held[mid] = reply
                timer = threading.Timer(hold_propose, release, (mid,))
                timer.daemon = True
                timer.start()
            else:
                send(reply)
        elif method == 'notifications/cancelled':
            params = msg.get('params') if isinstance(msg.get('params'), dict) else {}
            held.pop(params.get('requestId'), None)
        elif method == 'ping':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {}})
        elif mid is not None:
            send({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'method not found'}})


def _hold_from_env():
    try:
        return max(0.0, min(float(os.environ.get(HOLD_ENV, '0')), 120.0))
    except ValueError:
        return 0.0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.parse_args(argv)
    addr, token = os.environ.get('SCW_BRIDGE_ADDR'), os.environ.get('SCW_BRIDGE_TOKEN')
    if not addr or not token:
        raise SystemExit('the manager gives this server SCW_BRIDGE_ADDR and SCW_BRIDGE_TOKEN')
    serve(lambda op, tool, args: _ask(addr, token, op, tool, args), hold_propose=_hold_from_env())


if __name__ == '__main__':
    main()
