"""Send a whole finished Pi harness run to Langfuse, ON by default, and say plainly what happened. New file beside `harness_langfuse`.

Rules (tested in `tests/test_langfuse_run_export.py`):
* On unless SCW_LANGFUSE=0. Missing keys, a missing `langfuse` package, a failed send or a missing session log never change a run, its
  verdict or its score: `export_run` never raises and is called after the driver has finished.
* Never silent. `export_run` returns a report with a `headline` (the one line a run prints), counts and the reason for every row not sent.
  A run that sent nothing says so in capitals, so a run cannot go untraced without anyone noticing.
* NVIDIA route rows are withheld and counted, except Nemotron 3 Ultra (owner decision 2027-01-01, private Langfuse project). Qwen4 and the rest stay out.
* Keys are never read here except through `tracing.tracing_client`; the report holds only variable NAMES.
* Every plan passes the leak scan in `harness_langfuse.build_plan` (hidden keys, other fixtures' names); a refused plan is counted, not sent.
"""
import contextlib
import json
import shutil
from pathlib import Path

from . import harness_langfuse as hl
from . import tracing as t1
from . import tracing_v3 as t3


# Owner decision 2027-01-01 (Kish, "Yes let's have nemotron on langfuse"): Nemotron 3 Ultra runs may go to the owner's own private Langfuse project.
# Qwen4 and every other NVIDIA model stay withheld. `harness_langfuse.py` is bound by committed plans by file hash, so the allowance lives here and
# is applied by a narrow, temporary override of its `_is_nvidia` test; a later plan should move it into that module.
ALLOWED_NVIDIA_PREFIXES = ('nvidia/nemotron-3-ultra',)


def nvidia_allowed(model):
    m = str(model or '').lower()
    return any(m.startswith(p) for p in ALLOWED_NVIDIA_PREFIXES)


@contextlib.contextmanager
def _nvidia_allowance(model):
    """While building one plan for an allowed model, the NVIDIA test in `harness_langfuse` says no. Every other model is judged as before."""
    original = hl._is_nvidia
    hl._is_nvidia = lambda provider, m: False if nvidia_allowed(m) else original(provider, m)
    try:
        yield
    finally:
        hl._is_nvidia = original


def stage_harbor_sessions(rows, episodes_dir, dest):
    """Copy each Harbor episode's `pi_session` folder (episodes_dir/epNNNN, row n is ep n+1) into `dest` under the name the matcher expects.
    Returns how many rows got a log. Rows without a folder are simply absent and are reported later as 'no session log'."""
    staged = 0
    for n, r in enumerate(rows):
        ep = Path(episodes_dir) / ('ep%04d' % (n + 1))
        found = sorted(ep.rglob('pi_session')) if ep.is_dir() else []
        if not found:
            continue
        name = 'ep%04d-%s-%s-%s-r%s-1' % (n + 1, slug(r['model']), r['kind'], r['fixture_id'], r['repeat'])
        shutil.copytree(found[0], Path(dest) / name)
        staged += 1
    return staged


def slug(model):
    return ''.join(c if c.isalnum() else '_' for c in str(model))[:40]


def folder_key(path):
    """(model slug, kind, fixture, repeat) out of a diagnostics folder name `epNNNN-<slug>-<kind>-<fixture>-r<N>-<pid>` (a slug has no dash)."""
    bits = Path(path).name.split('-', 3)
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


def _report(state, rows, sent=0, withheld=0, missing=0, refused=0, failed=0, dry=False, detail=''):
    untraced = len(rows) - sent
    if dry:
        head = 'LANGFUSE (dry run): %d of %d rows would be sent, %d NVIDIA withheld, %d without a session log, %d refused, %d failed' % (sent, len(rows), withheld, missing, refused, failed)
    elif state == 'on' and sent == len(rows):
        head = 'LANGFUSE: all %d rows sent' % sent
    elif state == 'on':
        head = 'LANGFUSE: %d of %d rows sent; NOT SENT: %d NVIDIA withheld (trial terms), %d without a session log, %d refused by the leak scan, %d failed' % (sent, len(rows), withheld, missing, refused, failed)
    elif state == 'off_by_switch':
        head = 'LANGFUSE: NOTHING SENT, tracing was switched off (SCW_LANGFUSE=0); %d rows untraced' % len(rows)
    elif state == 'no_keys':
        head = 'LANGFUSE: NOTHING SENT, missing %s; %d rows untraced. Set them and run scripts/harness_langfuse_export.py RUN_ID' % (detail, len(rows))
    else:
        head = 'LANGFUSE: NOTHING SENT (%s); %d rows untraced. Run scripts/harness_langfuse_export.py RUN_ID later' % (detail, len(rows))
    return {'headline': head, 'state': state, 'rows': len(rows), 'sent': sent, 'untraced': untraced, 'nvidia_withheld': withheld,
            'no_session_log': missing, 'refused': refused, 'failed': failed, 'dry_run': dry, 'detail': detail}


def export_run(run_dir, diag_dir, run_id, *, env=None, client=None, dry_run=False, run_label=None, propagate=None):
    """Send every row of a finished run. Never raises. Returns the report dict (see `_report`)."""
    rows = []
    try:
        rows_path = Path(run_dir) / 'rows.jsonl'
        rows = [json.loads(x) for x in rows_path.read_text().splitlines() if x.strip()]
        status = t3.tracing_status(env)
        state = status['state']
        if not dry_run:
            if state != 'on':
                return _report(state, rows, detail=', '.join(status['missing']))
            if client is None:
                client = t3.tracing_client(env)
        folders = sorted(p for p in Path(diag_dir).glob('ep*') if p.is_dir()) if Path(diag_dir).is_dir() else []
        matched = match(rows, folders)
        fixtures = sorted({r['fixture_id'] for r in rows})
        label = run_label or 'harness-pilot-' + str(run_id)
        sent = withheld = missing = refused = failed = 0
        for n, row in enumerate(rows):
            if hl._is_nvidia(row.get('provider'), row.get('model')) and not nvidia_allowed(row.get('model')):
                withheld += 1
                continue
            if n not in matched:
                missing += 1
                continue
            others = [f for f in fixtures if f != row['fixture_id']]
            try:
                session = hl.read_session(matched[n])
                with _nvidia_allowance(row.get('model')):
                    if dry_run:
                        hl.build_plan(session, row, run_label=label, private_strings=others)
                        sent += 1
                        continue
                    res = hl.export_episode(session, row, client, run_label=label, private_strings=others, propagate=propagate)
            except t1.TraceLeakError:
                refused += 1
                continue
            except Exception:  # noqa: BLE001 - only counted; a message could carry request data
                failed += 1
                continue
            if res.get('exported'):
                sent += 1
            elif res.get('error_class') in ('TraceLeakError', 'NotExported'):
                refused += 1
            elif res.get('reason') == 'error':
                failed += 1
            else:
                missing += 1 if res.get('reason') != 'not sent' else 0
        return _report('on', rows, sent, withheld, missing, refused, failed, dry_run, '')
    except t1.TracingUnavailable:
        return _report('unavailable', rows, detail='the langfuse package is not installed')
    except Exception as exc:  # noqa: BLE001
        return _report('unavailable', rows, detail='export error ' + type(exc).__name__)


def report_after_run(run_dir, diag_dir, run_id, *, env=None, printer=print):
    """What a run script calls once the driver is done (also after a stop): export, print the headline, keep the report beside the git-ignored
    session logs (never in the run's committed folder). Never raises and never changes the run's exit code."""
    try:
        rep = export_run(run_dir, diag_dir, run_id, env=env)
        printer(rep['headline'])
        try:
            d = Path(diag_dir)
            d.mkdir(parents=True, exist_ok=True)
            (d / ('langfuse_export_%s.json' % run_id)).write_text(json.dumps(rep, indent=2))
        except OSError:
            pass
        return rep
    except Exception as exc:  # noqa: BLE001
        printer('LANGFUSE: NOTHING SENT (report error %s)' % type(exc).__name__)
        return None
