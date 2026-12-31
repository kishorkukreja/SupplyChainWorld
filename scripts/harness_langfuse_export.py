"""Send a finished Pi harness run to Langfuse, from the committed run rows and Pi's session logs kept on this machine.

    PYTHONPATH=src python scripts/harness_langfuse_export.py RUN_ID [--dry-run] [--diag DIR]

Off unless SCW_LANGFUSE=1 and the Langfuse variables are set; --dry-run builds and checks every plan and sends nothing. The NVIDIA route is
never sent. A session log is matched to a run row by model, kind, fixture and repeat, taking the latest unused log that started before the
row was written; a row with no log is reported, not guessed. Reads no key, prints no key, writes nothing to the repository."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from supplychainworld import harness_langfuse as hl  # noqa: E402
from supplychainworld import tracing as t1  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'


def slug(model):
    return ''.join(c if c.isalnum() else '_' for c in str(model))[:40]


def folder_key(path):
    """(model slug, kind, fixture, repeat) out of a diagnostics folder name `epNNNN-<slug>-<kind>-<fixture>-r<N>-<pid>` (a slug has no dash)."""
    bits = path.name.split('-', 3)
    if len(bits) < 4 or bits[2] not in ('probe', 'episode'):
        return None
    rest, _, _pid = bits[3].rpartition('-')
    fixture, sep, repeat = rest.rpartition('-r')
    return (bits[1], bits[2], fixture, repeat) if sep else None


def session_start(path):
    try:
        header, _ = hl.read_session(path)
        return str(header.get('timestamp') or '')
    except hl.NotExported:
        return ''


def match(rows, folders):
    """For each row, the folder of its episode: same key, started before the row was written, latest first, each folder once."""
    used, out = set(), {}
    info = [(f, folder_key(f), session_start(f)) for f in folders]
    for n, row in enumerate(rows):
        want = (slug(row['model']), row['kind'], row['fixture_id'], str(row['repeat']))
        cands = [(start, f) for f, key, start in info if key == want and f not in used and start and start.replace('Z', '') <= (row.get('utc') or 'z').replace('Z', '')]
        if cands:
            _, f = max(cands, key=lambda c: c[0])
            used.add(f)
            out[n] = f
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('run_id')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--diag', default=str(CHECK / 'diagnostics'))
    a = ap.parse_args(argv)
    run_dir = CHECK / 'runs' / a.run_id
    rows = [json.loads(x) for x in (run_dir / 'rows.jsonl').read_text().splitlines() if x.strip()]
    folders = sorted(p for p in Path(a.diag).glob('ep*') if p.is_dir())
    matched = match(rows, folders)
    fixtures = sorted({r['fixture_id'] for r in rows})
    client = None if a.dry_run else t1.tracing_client()
    if not a.dry_run and client is None:
        print('tracing is off (needs SCW_LANGFUSE=1 and the Langfuse variables); use --dry-run to check the plans')
        return 2
    sent = skipped = missing = 0
    for n, row in enumerate(rows):
        if hl._is_nvidia(row.get('provider'), row.get('model')):
            skipped += 1
            continue
        if n not in matched:
            missing += 1
            print('no session log for row %d (%s %s %s r%s)' % (n, row['model'], row['kind'], row['fixture_id'], row['repeat']))
            continue
        others = [f for f in fixtures if f != row['fixture_id']]
        if a.dry_run:
            p = hl.build_plan(hl.read_session(matched[n]), row, run_label='harness-pilot-' + a.run_id, private_strings=others)
            print('ok row %d %s: %d observations, %d scores' % (n, p['trace_id'][:8], len(p['children']), len(p['scores'])))
            sent += 1
        else:
            res = hl.export_episode(hl.read_session(matched[n]), row, client, run_label='harness-pilot-' + a.run_id, private_strings=others)
            print('row %d: %s' % (n, 'sent' if res['exported'] else res))
            sent += 1 if res['exported'] else 0
    print('%s: %d episodes, %d NVIDIA rows left out, %d without a log' % ('would send' if a.dry_run else 'sent', sent, skipped, missing))
    return 0


if __name__ == '__main__':
    sys.exit(main())
