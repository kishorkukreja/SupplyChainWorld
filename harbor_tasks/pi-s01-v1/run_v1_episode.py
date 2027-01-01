#!/usr/bin/env python3
"""Run the v1 manager and stock Pi on one episode inside the container, as the unprivileged `agent` user.

The same shell as run_pi_episode.py (probe, model relay, a watchdog that writes the record on a time limit, a crash or a stop, Pi's own session
files saved out before the container goes), with the v1 manager in place of the old one: the model only proposes one move per turn and this process
plays it. The world is reached only through the root daemon's socket. Every step is written to /logs/agent/v1 as it happens."""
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
import run_pi_episode as shell  # noqa: E402       # the probe and the argument parser are the same as the old shell's
import save_session  # noqa: E402
from supplychainworld import v1_container as vc  # noqa: E402

LOG_DIR = '/logs/agent'


def main(argv=None):
    a = shell.parser().parse_args(argv)
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(LOG_DIR + '/probe.json', 'w') as fh:
        json.dump(shell.probe(), fh, indent=1)
    model_relay.start(a.port)
    spec = json.load(open('/opt/agent/profile.json'))
    work = tempfile.mkdtemp(prefix='w', dir='/tmp')
    result = {'stop': None, 'profile': spec['profile'], 'harness': 'v1'}
    started = time.monotonic()

    def write_result():
        tmp = LOG_DIR + '/pi_result.json.tmp'
        with open(tmp, 'w') as fh:
            json.dump(result, fh)
        os.replace(tmp, LOG_DIR + '/pi_result.json')

    def save():
        try:
            result['session_saved'] = save_session.save_session(vc.sessions_dir(work), LOG_DIR + '/pi_session', a.token)
        except BaseException as exc:
            result['session_saved'] = {'error': type(exc).__name__}

    def stopped(signum, frame):
        result.update(stop='stopped: signal %d' % signum, seconds=round(time.monotonic() - started, 1))
        save()
        write_result()
        os._exit(0)
    signal.signal(signal.SIGTERM, stopped)

    def time_limit():
        result.update(stop='time_limit: episode over %d s' % a.timeout, seconds=round(time.monotonic() - started, 1))
        write_result()
        save()
        write_result()
        sys.stdout.flush()
        os._exit(0)
    watchdog = threading.Timer(a.timeout, time_limit)
    watchdog.daemon = True
    watchdog.start()
    try:
        summary = vc.run(spec, base_url='http://127.0.0.1:%d/v1' % a.port, token=a.token, model_id=a.model_id, log_dir=LOG_DIR, work_dir=work,
                         pi_timeout=a.timeout)
    except Exception as exc:
        watchdog.cancel()
        result.update(stop='driver_error: %s: %s' % (type(exc).__name__, str(exc)[:200]), seconds=round(time.monotonic() - started, 1))
        save()
        write_result()
        print(json.dumps(result))
        return 0
    watchdog.cancel()
    result['stop'] = summary['stats'].get('stop')
    result['manager'] = summary
    result['seconds'] = round(time.monotonic() - started, 1)
    save()
    write_result()
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
