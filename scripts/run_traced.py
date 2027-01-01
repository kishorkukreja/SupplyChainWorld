"""Run one of the live run scripts and then send its run to Langfuse, printing one `LANGFUSE:` line. Langfuse is on by default.

    PYTHONPATH=src python scripts/run_traced.py scripts/harness_benchmark_run.py [the script's own arguments]

Why a wrapper: the committed plans bind the run scripts by file hash, so the scripts are left as they are; this file is not bound. The script runs
exactly as before (same arguments, same exit code). The export happens after it has finished or stopped, never raises and never changes a
verdict, score, ledger or exit code. Run id: the script's `--resume ID` if given, else the newest run folder changed since this wrapper started."""
import json
import runpy
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

from supplychainworld import langfuse_run_export as lre  # noqa: E402
from supplychainworld import tracing_v3 as t3  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'


def find_run(args, since):
    if '--resume' in args and args.index('--resume') + 1 < len(args):
        return args[args.index('--resume') + 1]
    runs = [p for p in (CHECK / 'runs').glob('*') if (p / 'rows.jsonl').is_file() and (p / 'rows.jsonl').stat().st_mtime >= since - 1]
    return max(runs, key=lambda p: (p / 'rows.jsonl').stat().st_mtime).name if runs else None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print('usage: run_traced.py SCRIPT [args...]')
        return 2
    script, args = argv[0], argv[1:]
    st = t3.tracing_status()
    if st['state'] != 'on':
        print('LANGFUSE WARNING before the run: tracing is %s%s; this run will NOT be traced' % (st['state'], (' (missing ' + ', '.join(st['missing']) + ')') if st['missing'] else ''))
    else:
        try:
            import langfuse  # noqa: F401
        except ImportError:
            print('LANGFUSE WARNING before the run: the langfuse package is not installed (pip install -e .); this run will NOT be traced')
    since, code = time.time(), 0
    sys.argv = [script] + args
    try:
        runpy.run_path(script, run_name='__main__')
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        try:
            run_id = find_run(args, since)
            if run_id:
                lre.report_after_run(CHECK / 'runs' / run_id, CHECK / 'diagnostics', run_id)
            else:
                print('LANGFUSE: NOTHING SENT (no run folder found)')
        except Exception as exc:  # noqa: BLE001 - never changes the run's outcome
            print('LANGFUSE: NOTHING SENT (wrapper error %s)' % type(exc).__name__)
    return code


if __name__ == '__main__':
    sys.exit(main())
