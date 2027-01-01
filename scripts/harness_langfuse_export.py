"""Send a finished Pi harness run to Langfuse, from the committed run rows and Pi's session logs kept on this machine.

    PYTHONPATH=src python scripts/harness_langfuse_export.py RUN_ID [--dry-run] [--diag DIR]

On by default (SCW_LANGFUSE=0 switches it off) and needs the Langfuse variables; --dry-run builds and checks every plan and sends nothing. The NVIDIA route is
never sent. A session log is matched to a run row by model, kind, fixture and repeat, taking the latest unused log that started before the
row was written; a row with no log is reported, not guessed. Reads no key, prints no key, writes nothing to the repository."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from supplychainworld import langfuse_run_export as hlr  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'


slug, folder_key, session_start, match = hlr.slug, hlr.folder_key, hlr.session_start, hlr.match


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('run_id')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--diag', default=str(CHECK / 'diagnostics'))
    ap.add_argument('--harbor-episodes', help='folder of epNNNN Harbor episode folders (row n is ep n+1); their pi_session logs are staged in a temporary diagnostics folder')
    a = ap.parse_args(argv)
    run_dir = CHECK / 'runs' / a.run_id
    if a.harbor_episodes:
        import json
        import tempfile
        rows = [json.loads(x) for x in (run_dir / 'rows.jsonl').read_text().splitlines() if x.strip()]
        with tempfile.TemporaryDirectory() as d:
            print('staged %d session logs' % hlr.stage_harbor_sessions(rows, a.harbor_episodes, d))
            rep = hlr.export_run(run_dir, d, a.run_id, dry_run=a.dry_run)
    else:
        rep = hlr.export_run(run_dir, a.diag, a.run_id, dry_run=a.dry_run)
    print(rep['headline'])
    return 0 if (a.dry_run or rep['state'] == 'on') else 2


if __name__ == '__main__':
    sys.exit(main())
