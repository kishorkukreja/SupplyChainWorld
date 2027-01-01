"""One v1 episode through real stock Pi, the propose-only world and the manager loop (spec docs/harness-next-version-spec.md 5 and 10).

`run_episode` is the entry a rehearsal, a Harbor task or a benchmark script calls. It owns: the world session, the manager's loop, the loopback
bridge, the Pi session, and three files in `out_dir/v1`: the live log, the ledger and the summary. The model endpoint is given (`base_url`), so the
same code runs against a stand-in server now and the model shim later. It never reads a key and never calls the network itself.

Profiles:
  onestep_v9   propose-only, manager loop, four checks, fallback, live log, ledger. No plan gate, no adviser.
  planned_v9   onestep_v9 plus the plan gate and replan triggers.
  advised_v9   planned_v9 plus the manager-triggered adviser (needs `advisor`).
  previewed_v9 planned_v9 plus the what-if preview on every buy. previewed_advised_v9 has both (the late-order preview is an adviser trigger).
  skilled_v9   planned_v9 plus method notes chosen by the decision list. summed_v9 planned_v9 plus sums from the visible terms.
  helpers_v9   plan, preview, skills and sums. full_v5_v9 is helpers_v9 plus the adviser.
One part at a time is the rule: each profile adds one part to planned_v9 so each can be kept or dropped on its own scores.
All limits are PROVISIONAL starting values, needs practitioner value.
"""
import json
import tempfile
import uuid
from pathlib import Path

from . import episode_grade as eg
from . import harness_bare_check as bc
from . import harness_manager as hmg
from . import pi_proposer_session as ps
from . import v1_ledger as lg
from . import v1_livelog as ll
from . import v1_turn_loop as tl
from . import world_mcp_proposer as wp
from . import world_mcp_v9 as w9

def _p(plan=False, advisor=False, preview=False, skills=False, calculators=False):
    return {'plan_gate': plan, 'advisor': advisor, 'preview': preview, 'skills': skills, 'calculators': calculators}


PROFILES = {'onestep_v9': _p(), 'planned_v9': _p(plan=True), 'advised_v9': _p(plan=True, advisor=True), 'previewed_v9': _p(plan=True, preview=True),
            'previewed_advised_v9': _p(plan=True, advisor=True, preview=True), 'skilled_v9': _p(plan=True, skills=True),
            'summed_v9': _p(plan=True, calculators=True), 'helpers_v9': _p(plan=True, preview=True, skills=True, calculators=True),
            'full_v5_v9': _p(plan=True, advisor=True, preview=True, skills=True, calculators=True)}
DECISIONS = hmg.MANAGER_DIR / 'decisions_s01_v2.json'


class _Reader:
    """The model's read tools are answered by the loop from its own copy of the world's view, never by the world (the world counts every call)."""

    def __init__(self):
        self.loop = None

    def play(self, tool, args):
        return self.loop.read(tool, args)


def request_cap(fixture_id):
    """One per-episode request cap for every arm: the basic arm's (6 a day times the game's days, as in harness_bare_check), so limits cannot differ between arms."""
    return bc.REQUESTS_PER_DAY * w9.fixture_by_id(fixture_id)['horizon_days']


def run_episode(fixture_id, profile, *, base_url, model_id, out_dir=None, advisor=None, pi_timeout=120, max_requests='default'):
    """Runs one episode and returns its summary dict (also written to `out_dir/v1/summary.json`)."""
    max_requests = request_cap(fixture_id) if max_requests == 'default' else max_requests
    if profile not in PROFILES:
        raise ValueError('unknown profile %r' % (profile,))
    opts = PROFILES[profile]
    if opts['advisor'] and advisor is None:
        raise ValueError('the profile %s needs an advisor' % profile)
    if advisor is not None and not opts['advisor']:
        raise ValueError('the profile %s takes no advisor' % profile)
    out = Path(out_dir or tempfile.mkdtemp(prefix='scw-v1-'))
    vdir = out / 'v1'
    vdir.mkdir(parents=True, exist_ok=True)
    fixture = w9.fixture_by_id(fixture_id)
    session = w9.WorldSessionV9(fixture, str(out))
    port = tl.SessionPort(session)
    inbox, reader = wp.Inbox(), _Reader()
    log = ll.LogWriter(ll.FileSink(vdir / 'live_log.jsonl'))
    ledger_sink = ll.FileSink(vdir / 'ledger.jsonl')
    ledger = lg.LedgerWriter(ledger_sink)
    with wp.BridgeServer(reader, inbox, uuid.uuid4().hex) as bridge:
        with ps.ProposerPiSession(base_url=base_url, model_id=model_id, bridge_addr=bridge.address, bridge_token=bridge.token,
                                  workdir=str(vdir / 'pi'), session_dir=str(vdir / 'pi_sessions'), timeout=pi_timeout, max_tokens=hmg.STEPWISE_MAX_TOKENS) as pi:
            loop = tl.TurnLoop(ps.PiModelPort(pi, inbox), port, hmg.load_decisions(DECISIONS), log, ledger=ledger,
                               plan_gate=opts['plan_gate'], advisor=advisor if opts['advisor'] else None, preview=opts['preview'], max_requests=max_requests,
                               skills=hmg.load_skills() if opts['skills'] else None, calculators=opts['calculators'])
            reader.loop = loop
            stats = loop.run()
            record = pi.run_record()
    session._write_episode()
    grade = eg.grade_episode(fixture_id, out / 'episode.json')
    summary = {'schema': 'harness-v1-episode-1', 'profile': profile, 'fixture': fixture_id, 'config_hash': record['config_hash'], 'stats': stats,
               'pi_events': record['event_count'], 'live_log_problems': ll.verify(ll.FileSink(vdir / 'live_log.jsonl').load()),
               'ledger_problems': lg.verify(ledger_sink.load()), 'audit_problems': ll.audit(ll.FileSink(vdir / 'live_log.jsonl').load()),
               'grade': grade}
    (vdir / 'summary.json').write_text(json.dumps(summary, sort_keys=True, indent=1, default=str))
    return summary
