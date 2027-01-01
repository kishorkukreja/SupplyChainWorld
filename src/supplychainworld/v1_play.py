"""The part of a v1 episode that runs inside a sealed container as well as on the host: the profile table and the manager's whole game against any world port.

No world code and no checker code is imported here (the agent folder of a Harbor task must hold none, and a test checks the import closure)."""
import uuid
from pathlib import Path

from . import harness_manager as hmg
from . import pi_proposer_session as ps
from . import v1_ledger as lg
from . import v1_livelog as ll
from . import v1_turn_loop as tl
from . import world_mcp_proposer as wp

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




def play_game(profile, world_port, *, base_url, model_id, vdir, advisor=None, pi_timeout=120, max_requests=None, api_key=None, workdir=None, session_dir=None):
    """The manager's whole game against any world port: wires the live log, the ledger, the bridge, Pi and the loop. Used by `run_episode` (host, in-process
    world) and by the container entry (`v1_container`, the world behind a relay). Returns (stats, run record, log sink, ledger sink). Files go in `vdir`."""
    opts = PROFILES[profile]
    vdir = Path(vdir)
    vdir.mkdir(parents=True, exist_ok=True)
    inbox, reader = wp.Inbox(), _Reader()
    log_sink = ll.FileSink(vdir / 'live_log.jsonl')
    log = ll.LogWriter(log_sink)
    ledger_sink = ll.FileSink(vdir / 'ledger.jsonl')
    ledger = lg.LedgerWriter(ledger_sink)
    extra = {'api_key': api_key} if api_key else {}
    with wp.BridgeServer(reader, inbox, uuid.uuid4().hex) as bridge:
        with ps.ProposerPiSession(base_url=base_url, model_id=model_id, bridge_addr=bridge.address, bridge_token=bridge.token,
                                  workdir=str(workdir or vdir / 'pi'), session_dir=str(session_dir or vdir / 'pi_sessions'), timeout=pi_timeout,
                                  max_tokens=hmg.STEPWISE_MAX_TOKENS, **extra) as pi:
            loop = tl.TurnLoop(ps.PiModelPort(pi, inbox), world_port, hmg.load_decisions(DECISIONS), log, ledger=ledger,
                               plan_gate=opts['plan_gate'], advisor=advisor if opts['advisor'] else None, preview=opts['preview'], max_requests=max_requests,
                               skills=hmg.load_skills() if opts['skills'] else None, calculators=opts['calculators'])
            reader.loop = loop
            stats = loop.run()
            record = pi.run_record()
    return stats, record, log_sink, ledger_sink
