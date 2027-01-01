"""Rehearse every built v1 profile on every S01 case with a stand-in model server (no live model, no cost) and print one table.

Per game it reports: turns, model requests, input size (characters of decision messages, total and largest), plays, bad proposals, the stop reason,
the live-log and ledger problems, and the independent checker's numbers. The stand-in only reads the legal-moves line and plays a fixed simple policy,
so the table shows how the harness behaves, never how a model would score. Usage: PYTHONPATH=src:tests python scripts/v1_rehearsal.py [out.json]
"""
import json
import sys
import tempfile

sys.path.insert(0, 'tests')
from supplychainworld import harness_standin as hs  # noqa: E402
from supplychainworld import v1_episode as ep  # noqa: E402
from test_v1_episode import reading_policy  # noqa: E402
from test_v1_plan import CASES  # noqa: E402

PROFILES = ('onestep_v9', 'planned_v9', 'previewed_v9', 'skilled_v9', 'summed_v9', 'helpers_v9')


def main(out_path=None):
    rows = []
    for profile in PROFILES:
        for fixture in CASES:
            with hs.StandinServer(policy=reading_policy) as srv:
                s = ep.run_episode(fixture, profile, base_url=srv.base_url, model_id=hs.MODEL_ID, out_dir=tempfile.mkdtemp(prefix='scw-reh-'))
            st = s['stats']
            rows.append({'profile': profile, 'fixture': fixture, 'turns': st['turns'], 'requests': st['model_requests'], 'input_chars': st['prompt_chars'],
                         'max_message_chars': st['max_prompt_chars'], 'plays': st['plays'], 'bad': sum(st['bad'].values()), 'stop': st['stop'],
                         'record_problems': len(s['live_log_problems']) + len(s['ledger_problems']) + len(s['audit_problems'])})
    print('%-14s %-26s %5s %8s %10s %8s %5s %4s %-9s %s' % ('profile', 'case', 'turns', 'requests', 'input_chr', 'max_msg', 'plays', 'bad', 'stop', 'record_problems'))
    for r in rows:
        print('%-14s %-26s %5d %8d %10d %8d %5d %4d %-9s %d' % (r['profile'], r['fixture'], r['turns'], r['requests'], r['input_chars'], r['max_message_chars'], r['plays'], r['bad'], r['stop'], r['record_problems']))
    if out_path:
        with open(out_path, 'w') as fh:
            json.dump(rows, fh, indent=1, sort_keys=True)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
