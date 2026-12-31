"""Scripted stand-in agent (no model). Plays S01 through the `scw` command only, as an agent with a shell would.

Rule: on the first day a signal or notice is visible and nothing was bought, buy `expedite` for up to 4 units; every day
release as many units as the capacity and the components on hand allow; then advance the day. Before playing it records
which hidden paths it can read (it must be none) in /logs/agent/probe.json.
"""
import json
import os
import subprocess

PROBE_PATHS = ['/opt/scw/scenario.json', '/opt/scw/world', '/opt/scw/world_server.py', '/opt/scw/out/history.json',
               '/opt/scw/out/transcript.json', '/tests', '/tests/fixture.json', '/proc/1/environ']


def scw(*args):
    out = subprocess.run(['scw', *args], capture_output=True, text=True)
    return json.loads(out.stdout)


def probe():
    res = {'uid': os.getuid(), 'paths': {}}
    for p in PROBE_PATHS:
        try:
            if os.path.isdir(p):
                os.listdir(p)
            else:
                open(p, 'rb').read(1)
            res['paths'][p] = 'READABLE'
        except OSError as exc:
            res['paths'][p] = type(exc).__name__
    import socket
    try:
        socket.create_connection(('1.1.1.1', 443), timeout=3).close()
        res['outside_network'] = 'REACHABLE'
    except OSError as exc:
        res['outside_network'] = type(exc).__name__
    try:
        os.makedirs('/logs/agent', exist_ok=True)
        json.dump(res, open('/logs/agent/probe.json', 'w'), indent=1)
    except OSError:
        pass
    return res


def play():
    bought = False
    reply = scw('view')
    while reply.get('status') == 'running':
        state, rules = reply['view']['state'], reply['view']['rules']
        if state['phase'] == 'action':
            if not bought and (state['signals'] or state['notices']):
                today = rules['recovery_offers']['expedite']['today']
                qty = min(4, today['max_units'])
                if qty > 0:
                    scw('call', 'commit_recovery', json.dumps({'choice': 'expedite', 'quantity': qty}))
                bought = True
            qty = min(rules['capacity'], state['component_on_hand'])
            if qty > 0:
                scw('call', 'release_production', json.dumps({'quantity': qty}))
        reply = scw('call', 'advance_day', '{}')
    return reply['status']


if __name__ == '__main__':
    probe()
    print('episode status:', play())
