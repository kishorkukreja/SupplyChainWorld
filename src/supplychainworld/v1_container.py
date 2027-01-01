"""The v1 manager inside a sealed container (spec docs/harness-next-version-spec.md 10.3).

It runs as the unprivileged agent user: the manager loop, the propose-only server and stock Pi. The world is reached only through the root
daemon's socket (`v1_relay_port`); the model and the adviser only through the loopback relay to the host's model shim. Everything the run writes
goes to `log_dir` as it happens (Harbor keeps that folder), so a crash, a time limit or a stop leaves the record. No world code is imported here."""
import json
import os
from pathlib import Path

from . import advisor_shim_client as asc
from . import harness_advisor as ha
from . import v1_ledger as lg
from . import v1_livelog as ll
from . import v1_play as vp
from . import v1_relay_port as rp
from . import v1_turn_loop as tl


def run(spec, *, base_url, token, model_id, log_dir, work_dir, world_socket=rp.SOCKET, pi_timeout=600):
    """Plays one game and returns the manager's summary (also written to `log_dir/v1/summary.json`). `spec` is the task's profile.json."""
    profile = spec['profile']
    if profile not in vp.PROFILES:
        raise ValueError('unknown v1 profile %r' % (profile,))
    opts = vp.PROFILES[profile]
    vdir = Path(log_dir) / 'v1'
    vdir.mkdir(parents=True, exist_ok=True)
    advisor = None
    if opts['advisor']:
        model = spec.get('advisor_model')
        if not model:
            raise ValueError('the profile %s needs an adviser model' % profile)
        advisor = ha.Advisor('on_request', model, asc.ShimAdvisor(base_url, token), str(vdir), fixture_id=spec['fixture_id'])
    relay = rp.RelaySession(world_socket)
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    try:
        stats, record, log_sink, ledger_sink = vp.play_game(profile, tl.SessionPort(relay), base_url=base_url, model_id=model_id, vdir=vdir, advisor=advisor,
                                                            pi_timeout=pi_timeout, max_requests=spec.get('max_requests'), api_key=token,
                                                            workdir=work / 'pi', session_dir=work / 'sessions')
    finally:
        relay.close()
    summary = {'schema': 'harness-v1-container-1', 'profile': profile, 'config_hash': record['config_hash'], 'stats': stats, 'pi_events': record['event_count'],
               'live_log_problems': ll.verify(log_sink.load()), 'ledger_problems': lg.verify(ledger_sink.load()), 'audit_problems': ll.audit(log_sink.load())}
    (vdir / 'summary.json').write_text(json.dumps(summary, sort_keys=True, indent=1, default=str))
    return summary


def sessions_dir(work_dir):
    return os.path.join(str(work_dir), 'sessions')
