"""Independent verdict for the Pi-in-Harbor tasks of S01 (v0.7 and v0.9 worlds).

Same logic as the first trial's check.py (copied beside it, that one stays as it was); the one addition is that the checker module follows the
record's own transcript schema: the v0.9 checker for a v0.9 record, the v0.7 checker otherwise. Both come from scw_verifier.

Uses ONLY the independent checker modules (scw_verifier, copied from dynamic_verifier_v4 to v7); no simulator code is
here. It never reads a pass flag from the run record: the checker recomputes the ledger, penalties and scorecard from
the world history and checks what the agent was shown. Reward is 1 only when the episode finished and the checker finds
no violation, so it says the RUN IS VALID, not that the policy was good: cost, service and the other metrics are written
next to it as separate numbers, never merged into one score.
"""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scw_verifier import dynamic_verifier_v7 as vf7  # noqa: E402
try:
    from scw_verifier import dynamic_verifier_v9 as vf9  # noqa: E402
except ImportError:                                     # a v0.7 task carries no v0.9 checker
    vf9 = None
V9_SCHEMA_PREFIX = 'dyn09'


def checker_for(transcript):
    """The checker that belongs to the record's schema. A v0.9 record with no v0.9 checker present is a rejection, never graded by the older one."""
    schema = str(transcript.get('schema', '')) if isinstance(transcript, dict) else ''
    if schema.startswith(V9_SCHEMA_PREFIX):
        if vf9 is None:
            raise ImportError('no v0.9 checker in this task')
        return vf9
    return vf7


def find_record_dir(root='/logs/artifacts'):
    hit = next(iter(glob.glob(os.path.join(root, '**', 'transcript.json'), recursive=True)
                    + glob.glob(os.path.join(root, '**', 'episode.json'), recursive=True)), None)
    return os.path.dirname(hit) if hit else None


def verdict_for(record_dir, fixture):
    """Return (reward_dict, verdict_dict) for one recorded run. Never raises on a bad record: that is reward 0."""
    scenario, horizon = fixture['scenario'], fixture['horizon_days']
    out = {'reward': 0, 'completed': 0, 'violations': -1}
    verdict = {'fixture_id': fixture['fixture_id'], 'codes': [], 'note': None}
    try:
        record = {}
        episode = os.path.join(record_dir, 'episode.json')
        if os.path.exists(episode):            # the world MCP server's own record (Pi tasks): one file with all three parts
            with open(episode) as fh:
                whole = json.load(fh)
            record = {'transcript': whole['transcript'], 'history': whole['history'], 'scorecard': whole['scorecard']}
        else:
            for name in ('transcript', 'history', 'scorecard'):
                with open(os.path.join(record_dir, name + '.json')) as fh:
                    record[name] = json.load(fh)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        verdict['note'] = 'run record missing or unreadable: %s' % type(exc).__name__
        return out, verdict
    transcript, history, card = record['transcript'], record['history'], record['scorecard']
    try:
        out['completed'] = 1 if transcript.get('status') == 'complete' else 0
        verdict['status'] = transcript.get('status')
        vf = checker_for(transcript)
        report = vf.verify_run(scenario, history, transcript, horizon_days=horizon, scorecard=card)
        observations = [{'state': a['view_before']['state'], 'rules': a['view_before']['rules'],
                         'lateness_cost': a['view_before']['lateness_cost'],
                         'last_outcome': a['view_before']['last_outcome']} for a in transcript['attempts']]
        leaks = vf.check_observations_for_leaks(scenario, observations)
    except Exception as exc:  # noqa: BLE001 - a record the checker cannot read is a rejection, not a crash
        out.update(reward=0, violations=-1)
        verdict['note'] = 'run record could not be checked: %s' % type(exc).__name__
        return out, verdict
    out['violations'] = len(report.violations) + len(leaks)
    verdict['codes'] = report.codes()
    verdict['leaks'] = leaks
    verdict['ignored_self_reports'] = report.ignored_self_reports
    out['reward'] = 1 if (out['completed'] and report.feasible and not leaks) else 0
    if report.scorecard and out['reward']:
        c, s = report.scorecard['cost'], report.scorecard['service']
        out.update(net_cost=c['net_cost'], service_penalties=c['service_penalties'], on_time_units=s['on_time_units'],
                   delivered_total=s['delivered_total'], otif_orders_met=s['otif_orders_met'])
    return out, verdict


def main(record_dir=None, fixture_path='/tests/fixture.json', verifier_dir='/logs/verifier'):
    with open(fixture_path) as fh:
        fixture = json.load(fh)
    record_dir = record_dir or find_record_dir()
    if record_dir is None:
        out, verdict = {'reward': 0, 'completed': 0, 'violations': -1}, {'note': 'no run record under /logs/artifacts'}
    else:
        out, verdict = verdict_for(record_dir, fixture)
    os.makedirs(verifier_dir, exist_ok=True)
    with open(os.path.join(verifier_dir, 'reward.json'), 'w') as fh:
        json.dump(out, fh)
    with open(os.path.join(verifier_dir, 'verdict.json'), 'w') as fh:
        json.dump(verdict, fh, indent=1)
    print(json.dumps({'reward': out, 'verdict': verdict}))


if __name__ == '__main__':
    main(*sys.argv[1:])
