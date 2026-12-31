"""Root-only world server for the Harbor trial of S01 v0.7.

It drives the real v0.7 `ObservableRunnerV7.run` with an agent callback that waits for calls from the `scw` client, so
the world is exactly the one the existing runner and tests use. After every call it writes the transcript, the world
history and the scorecard to /opt/scw/out; Harbor copies that directory out and gives it to the separate verifier. The
hidden scenario never leaves this process.
"""
import json
import os
import socketserver
import sys
import threading

sys.path.insert(0, '/opt/scw/world')
from supplychainworld.agent_runner_v7 import ObservableRunnerV7, ViewTracker  # noqa: E402
from supplychainworld.dynamic_v7 import OperationalWorldV7, ScenarioV7  # noqa: E402

OUT = '/opt/scw/out'
SOCK = '/run/scw/world.sock'
FIXTURE = json.load(open('/opt/scw/scenario.json'))


class Session:
    def __init__(self):
        self.cv = threading.Condition()
        self.world = OperationalWorldV7(FIXTURE['horizon_days'], scenario=ScenarioV7(**FIXTURE['scenario']))
        self.runner = ObservableRunnerV7(self.world)
        self.tracker = ViewTracker()
        self.view = None          # current full view, set while the runner waits for a call
        self.pending = None       # the call the client handed over
        self.waiting = False
        self.finished = False
        self.transcript = None
        threading.Thread(target=self._run, daemon=True).start()
        self._wait_for_runner()

    def _agent(self, observation):
        with self.cv:
            self.view = self.tracker.update(observation)
            self.waiting, self.pending = True, None
            self.cv.notify_all()
            self.cv.wait_for(lambda: self.pending is not None)
            call, self.pending, self.waiting = self.pending, None, False
        return None if call == 'stop' else call

    def _run(self):
        transcript = self.runner.run(self._agent)
        with self.cv:
            self.transcript, self.finished = transcript, True
            self._write()
            self.cv.notify_all()

    def _wait_for_runner(self):
        with self.cv:
            self.cv.wait_for(lambda: self.waiting or self.finished)

    def _write(self):
        os.makedirs(OUT, exist_ok=True)
        transcript = self.transcript if self.finished else self.runner.transcript()
        try:
            card = self.world.scorecard()
        except Exception:  # noqa: BLE001 - mid-run scorecard may not exist; the verifier then sees an incomplete run
            card = None
        for name, obj in (('transcript', transcript), ('history', self.world.history()), ('scorecard', card)):
            tmp = os.path.join(OUT, name + '.json.tmp')
            with open(tmp, 'w') as fh:
                json.dump(obj, fh)
            os.replace(tmp, os.path.join(OUT, name + '.json'))

    def status(self):
        return 'complete' if self.finished and self.transcript['status'] == 'complete' else (
            self.transcript['status'] if self.finished else 'running')

    def handle(self, msg):
        with self.cv:
            if self.finished:
                return {'status': self.status(), 'note': 'the episode has ended'}
            if msg.get('op') == 'view':
                return {'status': 'running', 'view': self.view}
            if msg.get('op') == 'finish':
                self.pending = 'stop'
            elif msg.get('op') == 'call':
                call = {'tool': msg.get('tool'), 'arguments': msg.get('arguments', {})}
                if msg.get('action_id') is not None:
                    call['action_id'] = msg['action_id']
                self.pending = call
            else:
                return {'error': 'unknown operation'}
            self.cv.notify_all()
            self.cv.wait_for(lambda: (self.waiting and self.pending is None) or self.finished)
            self._write()
            attempts = (self.transcript or self.runner.transcript())['attempts']
            last = attempts[-1] if attempts else {}
            reply = {'status': self.status(),
                     'last': {k: last.get(k) for k in ('tool', 'accepted', 'category', 'reason', 'result')}}
            if not self.finished:
                reply['view'] = self.view
            return reply


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            msg = json.loads(self.rfile.readline())
            if not isinstance(msg, dict):
                raise ValueError('not an object')
            reply = SESSION.handle(msg)
        except Exception as exc:  # noqa: BLE001 - a bad request must never stop the server
            reply = {'error': '%s: %s' % (type(exc).__name__, exc)}
        self.wfile.write((json.dumps(reply) + '\n').encode())


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


if __name__ == '__main__':
    SESSION = Session()
    SESSION._write()
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    srv = Server(SOCK, Handler)
    os.chmod(SOCK, 0o666)
    srv.serve_forever()
