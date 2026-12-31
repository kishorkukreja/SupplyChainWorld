"""Harbor agent that runs stock Pi inside the task container, with the model service on the HOST.

Everything that needs a key or a money rule stays here, on the host: the real `harness_model_shim` (free-only OpenRouter guard,
Sarvam INR cap and ledger, request cap, tool list check) listens on 127.0.0.1:PORT, and a bridge exposes it as a unix socket in
a folder the container mounts. The container has no network at all; its only way out is that socket, and it leads to the shim.
Inside the container the driver runs Pi as the unprivileged `agent` user.

This file ships only a STAND-IN model edge (a scripted mock behind the real shim). A live model needs Kish's go and a committed
plan, and is not wired here. Pick the edge with SCW_STANDIN=play (default), idle (does nothing; the run must then be rejected) or cover (many turns, sets off every harness part, see harbor_pi_coverage.py).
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
import time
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


TASK_DIR = Path(__file__).resolve().parent


def advisor_settings():
    """(advisor model or None) from the task's own world options: the model the profile's world server will ask."""
    opts = json.loads((TASK_DIR / 'environment' / 'world' / 'options.json').read_text())
    if not opts.get('advisor'):
        return None
    args = opts['server_args']
    return args[args.index('--advisor-model') + 1]


async def give_advisor_route(environment, port, token):
    """Hand the root-only world daemon the advisor route before the agent starts: the host's own model shim, through the same loopback relay as the
    model (the container has no other way out). A root-only file, so the agent user cannot read it; the daemon reads it when it starts the world server."""
    text = 'SCW_ADVISOR_URL=http://127.0.0.1:%d/v1\nSCW_ADVISOR_AUTH=%s\n' % (port, token)
    res = await environment.exec('umask 077 && printf %%s %s > /opt/scw/advisor.env' % shlex.quote(text), user='root', timeout_sec=60)
    if res.return_code not in (0, None):
        raise RuntimeError('could not give the world its advisor route')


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


DECISION_SCRIPTS = {
    # decision id -> the calls the covering stand-in makes in that decision's turn, in order. A call the world or a hook refuses is legal and recorded.
    'check_delay': [('read_state', {}), ('calc_lateness_cost', {'order_id': 'O1', 'days_late': 2}), ('ask_advisor', {}),
                    ('calc_whatif', {'buys': [{'choice': 'expedite', 'quantity': 4}], 'production': [4, 4]})],        # the last two only exist in profiles that have them
    'recovery_purchase': [('read_recovery_offers', {}), ('calc_recovery_cost', {'choice': 'expedite', 'quantity': 4}),
                          ('commit_recovery', {'choice': 'expedite', 'quantity': 999}),          # above the offer's unit limit: the before-hook blocks it
                          ('commit_recovery', {'choice': 'expedite', 'quantity': 4, 'action_id': 'cover-lot'})],
    'production_release': [('release_production', {'quantity': 999}),                             # above capacity: the before-hook blocks it
                           ('release_production', {'quantity': 4})],
    'advance': [('advance_day', {})],
}
PLAN_TEXT = 'Plan: watch the supplier signals and the lot arrival day, buy recovery only if the earliest order is at risk, release production each day material allows, protect the earliest order.'


def advisor_edge(seen, model):
    """The stand-in for the advisor model (a request with no tools, sent by the world server through the shim). It answers a fixed sentence and counts."""
    seen['advisor_requests'] = 0

    def edge(request):
        seen['advisor_requests'] += 1
        body = {'id': 'adv', 'model': model, 'choices': [{'index': 0, 'message': {'role': 'assistant',
                'content': 'Advice (stand-in): compare the earliest order date with the primary lot arrival day before buying.'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 200, 'completion_tokens': 20}}
        return 200, {}, json.dumps(body).encode()
    return edge


def _text_of(message):
    c = message.get('content')
    if isinstance(c, list):
        return ' '.join(part.get('text', '') for part in c if isinstance(part, dict))
    return c if isinstance(c, str) else ''


def coverage_edge(seen):
    """A scripted stand-in that takes MANY turns and reacts to what the harness sends: it answers the plan request in prose, and on each manager
    decision makes that decision's calls (calculators, a call the before-hook must block, the real purchase and release) and says "done".
    `seen` collects counts only (never message text): which markers the harness put in prompts, and how each tool call was answered."""
    state = {'queue': [], 'pending': {}, 'n': 0}
    for k in ('requests', 'skills_blocks', 'plan_blocks', 'plan_requests', 'first_prompts'):
        seen[k] = 0
    seen['decisions'], seen['tool_results'], seen['declared'] = {}, {}, []

    def edge(request):
        state['n'] += 1
        seen['requests'] += 1
        body = json.loads(request['body'])
        last = (body.get('messages') or [{}])[-1]
        text = _text_of(last)
        if last.get('role') == 'tool':
            name = state['pending'].pop(last.get('tool_call_id'), None)
            if name is not None:
                r = seen['tool_results'].setdefault(name, {'answered': 0, 'refused': 0})
                r['answered'] += 1
                low = text.lower()
                r['refused'] += 1 if ('"accepted": false' in low or '"accepted":false' in low or 'blocked' in low or 'error' in low) else 0
        else:
            state['queue'] = []
            if 'Notes on method' in text:
                seen['skills_blocks'] += 1
            if 'Your plan (written on day' in text:
                seen['plan_blocks'] += 1
            if text.startswith('Before the first action, write a short plan') or text.startswith('It is day') and 'Rewrite your plan' in text:
                seen['plan_requests'] += 1
                return _reply({'role': 'assistant', 'content': PLAN_TEXT}, 'stop', request)
            if text.startswith('Decision "'):
                did = text.split('"', 2)[1]
                seen['decisions'][did] = seen['decisions'].get(did, 0) + 1
                state['queue'] = list(DECISION_SCRIPTS.get(did, []))
            elif 'First observation' in text:
                seen['first_prompts'] += 1
        declared = {(t.get('function') or {}).get('name') for t in body.get('tools') or []}
        seen['declared'] = sorted(set(seen['declared']) | {d.replace('mcp__world__', '') for d in declared if d})
        while state['queue'] and declared and 'mcp__world__' + state['queue'][0][0] not in declared:
            state['queue'].pop(0)                                      # a call to a tool this profile does not have is skipped, not sent
        if state['queue']:
            name, args = state['queue'].pop(0)
            cid = 'k%d' % state['n']
            state['pending'][cid] = name
            msg = {'role': 'assistant', 'content': None, 'tool_calls': [
                {'id': cid, 'type': 'function', 'function': {'name': 'mcp__world__' + name, 'arguments': json.dumps(args)}}]}
            return _reply(msg, 'tool_calls', request)
        return _reply({'role': 'assistant', 'content': 'done'}, 'stop', request)
    return edge


def _reply(msg, finish, request):
    usage = {'prompt_tokens': max(1, len(request['body']) // 4), 'completion_tokens': 50}
    body = {'id': 'x', 'model': 'upstream', 'choices': [{'index': 0, 'message': msg, 'finish_reason': finish}], 'usage': usage}
    return 200, {}, json.dumps(body).encode()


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
        advisor_model = advisor_settings()
        if os.environ.get('SCW_SHIM_TOKEN'):
            limit = int(os.environ.get('SCW_TIMEOUT_SEC', 800))
            if advisor_model:
                await give_advisor_route(environment, port, os.environ['SCW_SHIM_TOKEN'])
            bridge = bridge_unix_to_tcp(os.path.join(sockdir, 'model.sock'), port)
            try:
                res = await environment.exec(driver_command(os.environ['SCW_MODEL_ID'], port, os.environ['SCW_SHIM_TOKEN'], limit), user='agent',
                                             timeout_sec=limit + 120)      # the driver stops itself at `limit` and writes its record; this is only the backstop
            finally:
                bridge.close()
            (Path(self.logs_dir) / 'driver.txt').write_text((res.stdout or '') + '\n' + (res.stderr or ''))
            return
        horizon = int(json.loads((Path(__file__).resolve().parent / 'tests' / 'fixture.json').read_text())['horizon_days'])
        calls = play_calls(horizon) if mode == 'play' else []
        seen = {}
        edge = coverage_edge(seen) if mode == 'cover' else scripted_edge(calls)
        if mode == 'slow':                          # a model too slow for the episode limit: the driver must still leave its record
            inner = edge

            def edge(request, _inner=inner):
                time.sleep(4)
                return _inner(request)
        models = [{'id': MODEL, 'provider': 'openrouter'}] + ([{'id': advisor_model, 'provider': 'sarvam', 'role': 'advisor'}] if advisor_model else [])
        from supplychainworld import sarvam_prices_advisor as sap       # the advisor is priced from its own table; the plan states the table's hash
        plan = hm.Plan(models, cap_inr=100.0, max_requests=40 * horizon + 50, max_output_tokens=8192,
                       advisor_price_sha256=sap.price_table_hash() if advisor_model else None)
        transports = {'openrouter': edge, 'sarvam': advisor_edge(seen, advisor_model)} if advisor_model else {'openrouter': edge}
        if advisor_model:
            # A STAND-IN advisor behind the real Sarvam wrapper: it must never touch the committed project ledger, so the throwaway ledger of the
            # test support is made current first. Only this stand-in path does this; the caller-owned shim (SCW_SHIM_TOKEN) is the live route.
            from supplychainworld import harness_sarvam_total as sat
            path = Path(tempfile.mkdtemp(prefix='scw-standin-ledger-')) / 'sarvam_total_ledger.jsonl'
            sat.seed(path, [])
            sat.LEDGER_PATH, sat.BASELINE, sat._test_mode = path, [], True      # the same switch the tests use; this process only
        with tempfile.TemporaryDirectory() as ledger:
            shim = hm.ModelShim(plan, transports, keys={'openrouter': 'mock-key-held-by-host', 'sarvam': 'mock-key-held-by-host'},
                                min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
            try:
                with hm.ShimServer(shim, port=port) as srv:
                    bridge = bridge_unix_to_tcp(os.path.join(sockdir, 'model.sock'), port)
                    if advisor_model:
                        await give_advisor_route(environment, port, srv.token)
                    try:
                        res = await environment.exec(driver_command(MODEL, port, srv.token, int(os.environ.get('SCW_STANDIN_LIMIT', 600))), user='agent', timeout_sec=800)
                    finally:
                        bridge.close()
                (Path(self.logs_dir) / 'driver.txt').write_text((res.stdout or '') + '\n' + (res.stderr or ''))
                (Path(self.logs_dir) / 'shim_accounting.json').write_text(json.dumps(shim.accounting(), default=str))
                (Path(self.logs_dir) / 'guard_flags.json').write_text(json.dumps({'flags': {p: g.leak_flags for p, g in shim.guards.items()},
                                                                                   'sarvam_rows': [r for r in shim.request_log if r.get('provider') == 'sarvam']}, default=str))      # which private marker, if any, stopped a request; no text
                if seen:
                    (Path(self.logs_dir) / 'prompts_seen.json').write_text(json.dumps(seen, sort_keys=True))
            finally:
                shim.close()
