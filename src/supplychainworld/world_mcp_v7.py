"""The S01 v0.7 world served over MCP (stdio), for stock Pi and any other harness (harness stage 1b, issue #101).

New file beside the v0.7 modules; nothing earlier is edited. The world, runner, transcript and independent checker are
the v0.7 ones. This module only adds a thin session around `ObservableRunnerV7` and a JSON-RPC loop.

* The Python side writes the run record. `episode.json` (transcript, history, scorecard) is written atomically after every
  call and is what the checker and replay read. Pi's own transcript is never evidence.
* Repeat safety: a `commit_recovery` carrying an `action_id` that was already used returns the FIRST answer and changes
  nothing (stock Pi's MCP client does not pass its tool call id, so the world's own action_id is the key). Calls with no id
  (`advance_day`, `release_production`, id-less commits) cannot be told from a deliberate repeat; that gap is documented
  in docs/harness-stage1.md and is a decision for a later world version.
* Crash rebuild: every applied call is appended to a journal before the reply is sent. A restarted server replays the
  journal through the same runner, which rebuilds the world and the first answers exactly.
* What the model sees per call: the outcome and the changes-only observation (first observation full), and for the read
  tools their data. The first full observation is `initial_observation()`; the Python runner puts it in the first prompt.

All numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json
import os
import sys
from pathlib import Path

from .agent_runner_v7 import ObservableRunnerV7
from .dynamic_demo_v7 import factory, load_fixtures

JOURNAL = 'journal.jsonl'
EPISODE = 'episode.json'


def fixture_by_id(fixture_id):
    for f in load_fixtures():
        if f['fixture_id'] == fixture_id:
            return f
    raise KeyError('unknown fixture %r' % (fixture_id,))


def split_action_id(tool, arguments):
    """Same step the v0.7 agent applies: an action_id inside commit_recovery arguments becomes the call's own."""
    call = {'tool': tool, 'arguments': arguments}
    if tool == 'commit_recovery' and isinstance(arguments, dict) and 'action_id' in arguments:
        args = dict(arguments)
        call = {'tool': tool, 'arguments': args, 'action_id': args.pop('action_id')}
    return call


class WorldSession:
    def __init__(self, fixture, out_dir=None):
        self.fixture = fixture
        self.out_dir = Path(out_dir) if out_dir else None
        self._sink = []
        self._runner = ObservableRunnerV7(factory(fixture, self._sink)())
        r = self._runner
        r._world.reset()
        r._reset_log()
        r._cursor = 0
        r._initial = {'view': r.view(), 'events': r._new_events()}
        r._status = 'running'
        self._pending = r._observe()        # the observation the agent holds now (the first one is the full view)
        self._first = json.loads(json.dumps(self._pending))
        self._first_answers = {}            # action_id -> the reply text of its first use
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

    # ---- what a caller may read
    def initial_observation(self):
        return json.loads(json.dumps(self._first))

    @property
    def world(self):
        return self._sink[0]

    def transcript(self):
        return self._runner.transcript()

    def episode(self):
        """Everything the independent checker and replay need, in one private record (never shown to an agent)."""
        t = self.transcript()
        done = t['final_state']['phase'] == 'complete'
        return {'fixture_id': self.fixture['fixture_id'], 'transcript': t, 'history': self.world.history(),
                'scorecard': self.world.scorecard() if done else None}

    # ---- the one write path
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
        if isinstance(aid, str) and aid and aid not in self._first_answers:
            self._first_answers[aid] = text
        return text

    def _finished(self):
        r = self._runner
        return r._status == 'complete' or len(r._attempts) >= r._total

    def call(self, tool, arguments):
        """Run one tool call. Returns the reply text. Never raises on bad input: the runner refuses and records it."""
        try:
            json.dumps(arguments)
        except (TypeError, ValueError):
            arguments = {'unserializable': repr(arguments)}
        aid = arguments.get('action_id') if tool == 'commit_recovery' and isinstance(arguments, dict) else None
        if isinstance(aid, str) and aid in self._first_answers:
            self.duplicates += 1
            return self._first_answers[aid]
        if self._finished():
            return json.dumps({'accepted': False, 'reason': 'the episode is over; no more calls are taken'})
        text = self._apply(tool, arguments)
        if self.out_dir:
            with open(self.out_dir / JOURNAL, 'a') as f:       # journal before reply: a crash after this is rebuilt
                f.write(json.dumps({'tool': tool, 'arguments': arguments}, sort_keys=True) + '\n')
                f.flush()
                os.fsync(f.fileno())
            self._write_episode()
        return text

    def _write_episode(self):
        tmp = self.out_dir / (EPISODE + '.tmp')
        tmp.write_text(json.dumps(self.episode()))
        os.replace(tmp, self.out_dir / EPISODE)


# ------------------------------------------------------------------ MCP over stdio

def _tools():
    path = Path(__file__).resolve().parents[2] / 'harness' / 'pi' / 'bare' / 'world_tools.json'
    return json.loads(path.read_text())


def serve(session, stdin=sys.stdin, stdout=sys.stdout):
    tools = _tools()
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
                'capabilities': {'tools': {}}, 'serverInfo': {'name': 'scw-world-v7', 'version': '0'}}})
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
    ap.add_argument('--dir', required=True, help='private directory for the journal and episode.json')
    a = ap.parse_args(argv)
    serve(WorldSession(fixture_by_id(a.fixture), a.dir))


if __name__ == '__main__':
    main()
