"""Grade one recorded S01 episode with the independent checker and replay, for any of the three transcript schemas.

`grade_episode(fixture_id, episode_path)` reads the world's own `episode.json` (never the agent's words), picks the checker and the
replay by the record's schema (v0.7 plain server, v0.8 checked or hooks server, v0.9 server), and returns plain data:
completed, verifier_feasible, violations, replay_reproduced, replay_differences, observation_leaks, schema, scorecard.
It never trusts a self-reported pass flag. It imports no simulator transition code of its own beyond the replay each version ships.
"""
import json
from pathlib import Path

from . import agent_runner_v7 as r7
from . import agent_runner_v8 as r8
from . import agent_runner_v9 as r9
from . import dynamic_verifier_v7 as v7
from . import dynamic_verifier_v9 as v9
from . import world_mcp_v7 as w7
from . import world_mcp_v9 as w9
from .dynamic_demo_v7 import factory as factory_v7


def fixture_for(fixture_id):
    """The fixture for a scenario id of either family (s07-* v0.7 and v0.8 servers, s09-* v0.9 server)."""
    return (w9 if str(fixture_id).startswith('s09-') else w7).fixture_by_id(fixture_id)


def grade_episode(fixture_id, episode_path):
    fixture = fixture_for(fixture_id)
    ep = json.loads(Path(episode_path).read_text())
    t = ep['transcript']
    schema = t.get('schema')
    done = t.get('status') == 'complete'
    if schema == r9.TRANSCRIPT_SCHEMA_V9:
        verify, replay, make, leaks = v9.verify_run, r9.replay_v9, (lambda: w9.factory_v9(fixture)()), v9.check_observations_for_leaks
    elif schema == r8.TRANSCRIPT_SCHEMA_V8:
        verify, replay, make, leaks = v7.verify_run, r8.replay_v8, factory_v7(fixture), v7.check_observations_for_leaks
    else:
        verify, replay, make, leaks = v7.verify_run, r7.replay_v7, factory_v7(fixture), v7.check_observations_for_leaks
    report = verify(fixture['scenario'], ep['history'], t, horizon_days=fixture['horizon_days'], scorecard=ep['scorecard'] if done else None)
    ok, diffs = replay(t, make)
    found = list(leaks(fixture['scenario'], ep['views'])) if 'views' in ep else []
    return {'schema': schema, 'completed': done, 'verifier_feasible': report.feasible,
            'violations': [v.get('code') if isinstance(v, dict) else str(v) for v in report.violations],
            'replay_reproduced': ok, 'replay_differences': list(diffs), 'observation_leaks': found,
            'scorecard': ep['scorecard'] if done else None}
