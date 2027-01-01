#!/usr/bin/env python3
"""Run stock Pi on one S01 episode inside the container, as the unprivileged `agent` user.

Pi gets: the Pi bare system prompt and the world tools over MCP (a pipe to the root world daemon), and one model route, the
loopback relay to the host's model service. This script never sees the scenario or the world code. It writes its own small
log to /logs/agent; the world's record is written by the root daemon and is what the verifier reads."""
import argparse
import json
import os
import signal
import sys
import tempfile
import threading
import time

sys.path.insert(0, '/opt/agent/src')
sys.path.insert(0, '/opt/agent')
import model_relay  # noqa: E402
import save_session  # noqa: E402
from supplychainworld import harness_managed_episode as hme  # noqa: E402
from supplychainworld import harness_pi_runner as pr  # noqa: E402


PROBE_PATHS = ['/opt/scw', '/opt/scw/options.json', '/opt/scw/src', '/opt/scw/out/episode.json', '/opt/scw/fixtures',
               '/opt/scw/world_daemon.py', '/tests', '/proc/1/environ']


def probe():
    """What this user can reach, recorded for the audit: the hidden folders and files must all be refused, and there must be no
    route to the outside world except the two local sockets."""
    import socket
    res = {'uid': os.getuid(), 'paths': {}}
    for p in PROBE_PATHS:
        try:
            os.listdir(p) if os.path.isdir(p) else open(p, 'rb').read(1)
            res['paths'][p] = 'READABLE'
        except OSError as exc:
            res['paths'][p] = type(exc).__name__
    try:
        socket.create_connection(('1.1.1.1', 443), timeout=3).close()
        res['outside_network'] = 'REACHABLE'
    except OSError as exc:
        res['outside_network'] = type(exc).__name__
    return res


def parser():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model-id', required=True)
    ap.add_argument('--port', type=int, required=True)
    ap.add_argument('--token', required=True)
    ap.add_argument('--timeout', type=int, default=600)
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    os.makedirs('/logs/agent', exist_ok=True)
    with open('/logs/agent/probe.json', 'w') as fh:
        json.dump(probe(), fh, indent=1)
    model_relay.start(a.port)
    spec = json.load(open('/opt/agent/profile.json'))
    first = open('/opt/agent/first_prompt.txt').read()
    builder_view = json.load(open('/opt/agent/builder_view.json'))
    work = tempfile.mkdtemp(prefix='w', dir='/tmp')
    result = {'stop': None, 'events': 0, 'profile': spec['profile']}
    started = time.monotonic()

    def write_result():
        tmp = '/logs/agent/pi_result.json.tmp'
        with open(tmp, 'w') as fh:
            json.dump(result, fh)
        os.replace(tmp, '/logs/agent/pi_result.json')

    def save():
        # Pi's own session files go to the folder Harbor keeps BEFORE the container is removed, on every way out: end, error, time limit, stop.
        try:
            result['session_saved'] = save_session.save_session(os.path.join(work, 'w', 'sessions'), '/logs/agent/pi_session', a.token)
        except BaseException as exc:     # never lose the episode's own record over this
            result['session_saved'] = {'error': type(exc).__name__}

    def stopped(signum, frame):
        result.update(stop='stopped: signal %d' % signum, seconds=round(time.monotonic() - started, 1))
        save()
        write_result()
        os._exit(0)
    signal.signal(signal.SIGTERM, stopped)

    def time_limit():
        # The whole episode, not one Pi call, has a wall-clock limit. Harbor kills the step a little after it, and a killed step would leave no
        # record: the record is written here first, so a model that is too slow is its own result and not a lost run.
        result.update(stop='time_limit: episode over %d s' % a.timeout, seconds=round(time.monotonic() - started, 1))
        write_result()
        save()
        write_result()
        sys.stdout.flush()
        os._exit(0)
    watchdog = threading.Timer(a.timeout, time_limit)
    watchdog.daemon = True
    watchdog.start()
    # The world server is not here: Pi's MCP command is the relay to the root daemon. The server's own arguments ride along after
    # the relay path (the relay ignores them) so Pi's config check still reads the arguments the daemon was started with.
    try:
        summary, stop = hme.run_agent(spec['profile'], spec['fixture_id'], first, builder_view, base_url='http://127.0.0.1:%d/v1' % a.port,
                                      token=a.token, model_id=a.model_id, workdir=work, world_dir='/opt/scw/out',
                                      max_decisions=spec['max_decisions'], pi_timeout=a.timeout, mcp_command='python3',
                                      mcp_args=['/opt/agent/mcp_relay.py'] + spec['server_args'], mcp_env={},
                                      max_tokens=spec.get('max_tokens', 4096))
    except Exception as exc:            # a crash is still a record with a reason, never a missing file
        watchdog.cancel()
        result.update(stop='driver_error: %s: %s' % (type(exc).__name__, str(exc)[:200]), seconds=round(time.monotonic() - started, 1))
        save()
        write_result()
        print(json.dumps(result))
        return 0
    watchdog.cancel()
    result['stop'] = stop
    result['manager'] = summary
    result['seconds'] = round(time.monotonic() - started, 1)
    save()
    write_result()
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
