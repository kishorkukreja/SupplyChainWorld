"""Harbor agent that runs stock Pi inside the task container, with the model service on the HOST.

Everything that needs a key or a money rule stays here, on the host: the real `harness_model_shim` (free-only OpenRouter guard,
Sarvam INR cap and ledger, request cap, tool list check) listens on 127.0.0.1:PORT, and a bridge exposes it as a unix socket in
a folder the container mounts. The container has no network at all; its only way out is that socket, and it leads to the shim.
Inside the container the driver runs Pi as the unprivileged `agent` user.

This file ships only a STAND-IN model edge (a scripted mock behind the real shim). A live model needs Kish's go and a committed
plan, and is not wired here. Pick the edge with SCW_STANDIN=play (default) or idle (does nothing; the run must then be rejected).
Environment the host launcher sets: SCW_REPO_ROOT, SCW_SOCKET_DIR (the folder mounted into the container), SCW_PORT (default 18099).
EXTERNAL SHIM: when SCW_SHIM_TOKEN is set the caller already runs the real model shim on 127.0.0.1:SCW_PORT (its own plan, ledger and
accounting) and this agent only bridges the container to it. SCW_MODEL_ID names the model, SCW_TIMEOUT_SEC the episode limit (default 800).
No stand-in is made and no accounting is written here; the caller's shim is the record.
"""
import asyncio
import json
import os
import shlex
import socket
import sys
import tempfile
import threading
from pathlib import Path

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

ROOT = Path(os.environ.get('SCW_REPO_ROOT') or Path(__file__).resolve().parents[2])      # the repository, for the real model shim
sys.path.insert(0, str(ROOT / 'src'))
from supplychainworld import harness_model_shim as hm  # noqa: E402

MODEL = 'nvidia/nemotron-3-ultra-550b-a55b:free'      # a free OpenRouter id; the guards admit it, nothing is sent anywhere
DEFAULT_PORT = 18099


def driver_command(model, port, token, timeout=600):
    """The in-container driver command. `--token=VALUE` in one word: a urlsafe token can start with '-', and argparse would read
    `--token -abc` as a missing value (this failed one run in five)."""
    return 'python3 /opt/agent/run_pi_episode.py --model-id=%s --port=%d --token=%s --timeout=%d' % (
        shlex.quote(model), port, shlex.quote(token), timeout)


def play_calls(horizon_days):
    """A fixed script that ignores observations: buy 4 units on day 1, release 4 and advance every day. Some calls are
    refused by the world (that is legal and recorded); the point is that a whole episode runs through real Pi."""
    calls, n = [], 0
    for day in range(horizon_days):
        if day == 0:
            n += 1
            calls.append(('c%d' % (len(calls) + 1), 'mcp__world__commit_recovery',
                          {'choice': 'expedite', 'quantity': 4, 'action_id': 'lot%d' % n}))
        calls.append(('c%d' % (len(calls) + 1), 'mcp__world__release_production', {'quantity': 4}))
        calls.append(('c%d' % (len(calls) + 1), 'mcp__world__advance_day', {}))
    return calls


def scripted_edge(calls):
    count = [0]

    def edge(request):
        count[0] += 1
        usage = {'prompt_tokens': max(1, len(request['body']) // 4), 'completion_tokens': 50}
        if count[0] <= len(calls):
            cid, name, args = calls[count[0] - 1]
            msg = {'role': 'assistant', 'content': None, 'tool_calls': [
                {'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}
            finish = 'tool_calls'
        else:
            msg, finish = {'role': 'assistant', 'content': 'done'}, 'stop'
        body = {'id': 'x', 'model': 'upstream', 'choices': [{'index': 0, 'message': msg, 'finish_reason': finish}], 'usage': usage}
        return 200, {}, json.dumps(body).encode()
    return edge


def bridge_unix_to_tcp(sock_path, port):
    """Expose the shim's loopback port as a unix socket (mode 0666) so the container can reach it through a mounted folder."""
    if os.path.exists(sock_path):
        os.unlink(sock_path)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock_path)
    os.chmod(sock_path, 0o666)
    srv.listen(16)

    def pipe(a, b):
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

    def serve_one(c):
        u = socket.create_connection(('127.0.0.1', port))
        t = threading.Thread(target=pipe, args=(u, c), daemon=True)
        t.start()
        pipe(c, u)
        t.join(5)
        c.close()
        u.close()

    def loop():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=serve_one, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return srv


class PiHarnessAgent(BaseAgent):
    capabilities = AgentCapabilities()

    @staticmethod
    def name() -> str:
        return 'scw-pi-harness'

    def version(self) -> str:
        return '0.1.0'

    async def setup(self, environment: BaseEnvironment) -> None:
        pass

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        sockdir = os.environ['SCW_SOCKET_DIR']
        port = int(os.environ.get('SCW_PORT', DEFAULT_PORT))
        mode = os.environ.get('SCW_STANDIN', 'play')
        if os.environ.get('SCW_SHIM_TOKEN'):
            limit = int(os.environ.get('SCW_TIMEOUT_SEC', 800))
            bridge = bridge_unix_to_tcp(os.path.join(sockdir, 'model.sock'), port)
            try:
                res = await environment.exec(driver_command(os.environ['SCW_MODEL_ID'], port, os.environ['SCW_SHIM_TOKEN'], limit), user='agent',
                                             timeout_sec=limit + 60)
            finally:
                bridge.close()
            (Path(self.logs_dir) / 'driver.txt').write_text((res.stdout or '') + '\n' + (res.stderr or ''))
            return
        horizon = int(json.loads((Path(__file__).resolve().parent / 'tests' / 'fixture.json').read_text())['horizon_days'])
        calls = play_calls(horizon) if mode == 'play' else []
        plan = hm.Plan([{'id': MODEL, 'provider': 'openrouter'}], cap_inr=1.0, max_requests=40 * horizon + 50, max_output_tokens=8192)
        with tempfile.TemporaryDirectory() as ledger:
            shim = hm.ModelShim(plan, {'openrouter': scripted_edge(calls)}, keys={'openrouter': 'mock-key-held-by-host'},
                                min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
            try:
                with hm.ShimServer(shim, port=port) as srv:
                    bridge = bridge_unix_to_tcp(os.path.join(sockdir, 'model.sock'), port)
                    try:
                        res = await environment.exec(driver_command(MODEL, port, srv.token), user='agent', timeout_sec=800)
                    finally:
                        bridge.close()
                (Path(self.logs_dir) / 'driver.txt').write_text((res.stdout or '') + '\n' + (res.stderr or ''))
                (Path(self.logs_dir) / 'shim_accounting.json').write_text(json.dumps(shim.accounting(), default=str))
            finally:
                shim.close()
