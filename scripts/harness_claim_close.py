"""Close a stale run claim, by the owner's decision, keeping every record.

A run that crashed (or was killed) leaves its claim `active` on the remote. A new run of a NEW plan refuses to start while that claim is held ("claimed"), and
a new plan cannot resume the old run. This marks the old claim `stopped` (epoch + 1) and writes the reason into the old run's state.json. It changes exactly two
files, the claim and that run's state.json; the run's rows, result and the spend ledger are never touched, and nothing is deleted. It spends nothing and calls no
model. It refuses unless the owner has said the old container is gone (--takeover), because a claim holder that still runs could finish an episode that spends.

    PYTHONPATH=src python scripts/harness_claim_close.py --run-id <id> --reason "<why>" --takeover
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from supplychainworld import harness_bare_run as hbr  # noqa: E402


class ClaimCloseError(Exception):
    pass


def close_claim(repo, run_id, reason, *, container_gone, remote=None):
    """Mark `run_id`'s claim stopped. Returns the new claim. Raises ClaimCloseError on anything it does not fully understand; changes nothing then."""
    if container_gone is not True:
        raise ClaimCloseError('the owner must state that the old container is gone (--takeover): it could still finish an episode that spends')
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 300:
        raise ClaimCloseError('give a reason of 1 to 300 characters')
    if not isinstance(run_id, str) or not run_id.isalnum():
        raise ClaimCloseError('run id must be letters and digits')
    remote = remote or hbr.Remote(repo)
    try:
        text = remote.remote_file(hbr.CLAIM_REL)
        claim = json.loads(text) if text else None
    except (ValueError, hbr.RunStopped) as exc:
        raise ClaimCloseError('the claim on the remote cannot be read; not guessing') from exc
    if not isinstance(claim, dict) or claim.get('run_id') != run_id:
        raise ClaimCloseError('the claim on the remote is not run %s' % run_id)
    if claim.get('status') not in ('active', 'paused_checkpoint'):
        raise ClaimCloseError('the claim says the run is %r: nothing to close' % claim.get('status'))
    if not isinstance(claim.get('epoch'), int):
        raise ClaimCloseError('the claim has no epoch')
    state_rel = '%s/%s/state.json' % (hbr.RUNS_REL, run_id)
    rows_rel = '%s/%s/rows.jsonl' % (hbr.RUNS_REL, run_id)
    state_text, rows_text = remote.remote_file(state_rel), remote.remote_file(rows_rel)
    if state_text is None or rows_text is None:
        raise ClaimCloseError('the run records are not on the remote; not closing a claim whose records cannot be kept')
    try:
        state = json.loads(state_text)
    except ValueError as exc:
        raise ClaimCloseError('the run state is not valid JSON') from exc
    if not isinstance(state, dict):
        raise ClaimCloseError('the run state is not a JSON object')
    new_claim = dict(claim, status='stopped', epoch=claim['epoch'] + 1, updated_utc=hbr._utc(), closed_note=reason.strip())
    new_state = dict(state, status='stopped', closed_note=reason.strip())
    hbr._write(Path(repo) / hbr.CLAIM_REL, json.dumps(new_claim, indent=1, sort_keys=True) + '\n')
    hbr._write(Path(repo) / state_rel, json.dumps(new_state, indent=1, sort_keys=True) + '\n')
    remote.commit_and_push([hbr.CLAIM_REL, state_rel], 'Close the stale claim of run %s (owner decision): %s' % (run_id, reason.strip()[:120]),
                           verify=[hbr.CLAIM_REL, state_rel])
    return new_claim


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--run-id', required=True)
    ap.add_argument('--reason', required=True)
    ap.add_argument('--takeover', action='store_true', help='the owner says the old container is gone')
    ap.add_argument('--repo', default=str(ROOT))
    a = ap.parse_args(argv)
    try:
        claim = close_claim(a.repo, a.run_id, a.reason, container_gone=a.takeover)
    except (ClaimCloseError, hbr.PushFailed, hbr.RunStopped) as exc:
        print('NOT CLOSED:', exc)
        return 2
    print('CLOSED', json.dumps({k: claim[k] for k in ('run_id', 'status', 'epoch')}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
