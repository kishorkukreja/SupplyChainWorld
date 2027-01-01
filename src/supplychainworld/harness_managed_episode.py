"""The agent side of one S01 episode for a named profile (issue #60): Pi, the world server and the manager, with the model reached only
through a base URL and a token the caller passes. No key, no model transport and no ledger live here, so the same function runs on the host
today and inside a sealed container (Harbor) tomorrow, where the model shim stays on the host.

`run_agent` starts the world server the profile asks for (`harness_profiles.world_server_args`), starts Pi, and either sends the first message
alone (a profile with the manager off, the plain Pi path) or hands the session to `harness_manager.ManagedEpisode`. It returns the manager's
summary (counts and hashes only, never model text) and a stop reason, or None. Grading and the request log are the caller's: the world's own record
in `world_dir` is the evidence.
"""
import sys
from pathlib import Path

from . import harness_config as hc
from . import harness_context as hx
from . import harness_manager as hmg
from . import harness_pi_runner as pr
from . import harness_profiles as hprof

ROOT = Path(__file__).resolve().parents[2]
OUTPUT_TOKENS = hmg.STEPWISE_MAX_TOKENS     # what Pi may ask for per reply in a benchmark run, for every profile (issue #172; it was 4096)


def run_agent(profile, fixture_id, first_prompt, builder_view, *, base_url, token, model_id, workdir, world_dir, max_decisions, pi_timeout=300,
              mcp_command=None, mcp_args=None, mcp_env=None, advisor_model=None, max_tokens=4096):
    """Run Pi to the end of the episode. `builder_view` is the world's first observation (what the context builder is told first).
    Returns (manager summary or None, stop reason or None).
    Every prompt ends at once when the world reports the episode complete (`stop_when`), for both profiles, so Pi sends no request after the game.
    `max_tokens` is what Pi may ask for per reply (4096 before issue #172); a stepwise profile adds the pacing suffix to the system prompt.
    `mcp_command`, `mcp_args` and `mcp_env` replace the world server this function starts itself (the profile's own server, on the host).
    A sealed container passes the command of a relay to a world server it cannot reach otherwise; all three default to the host path."""
    s4, base = hprof.stage4_for(profile)
    decisions = hprof.decisions_path_for(profile)
    managed, stop, summary = None, None, None
    env = {'PYTHONPATH': str(ROOT / 'src')} if mcp_env is None else dict(mcp_env)
    if hprof.advisor_model_for(profile, advisor_model):
        env.update({'SCW_ADVISOR_URL': base_url, 'SCW_ADVISOR_AUTH': token})      # the host's shim holds the key and charges the ledger
    command = mcp_command or sys.executable
    args = list(mcp_args) if mcp_args is not None else hprof.world_server_args(profile, fixture_id, world_dir, advisor_model)
    try:
        with pr.PiRpcSession(base_url=base_url, model_id=model_id, workdir=str(Path(workdir) / 'w'), mcp_command=command, mcp_env=env,
                             timeout=pi_timeout, api_key=token, switches=base,
                             mcp_args=args, max_tokens=max_tokens,
                             system_suffix=hmg.STEPWISE_TEMPLATES['system_suffix'] if s4.get('stepwise') == 'on' else '',
                             stop_when=hmg.episode_complete) as s:
            if s4['manager'] == 'off':
                s.prompt(first_prompt)
            else:
                builder = hx.ContextBuilder(base, fixture_id=fixture_id)
                builder.observe(builder_view)
                managed = hmg.ManagedEpisode(s, builder, hprof.switches_for(profile), decisions_path=decisions, first_prompt=first_prompt, max_decisions=max_decisions)
                summary = managed.run()
    except pr.PiError as exc:
        stop = 'pi_error: %s' % str(exc)[:200]
        summary = managed.summary() if managed is not None else None
    except hx.ContextLeak as exc:
        stop = 'pi_error: a prompt was refused before it was sent (%s)' % str(exc)[:120]
    if summary and summary.get('stop') not in ('complete', None) and not stop:
        stop = 'manager: %s' % summary['stop']
    return summary, stop
