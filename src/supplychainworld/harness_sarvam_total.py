"""The one project-wide Sarvam ledger (issue #107, owner decision 2026-12-29): INR 10000 in TOTAL across all runs.

Why a file in the repository: a fresh container starts with an empty disk, so any ledger kept only in a run directory would
read as zero spend. This ledger is committed, starts from the spend already recorded, and every Sarvam plan must open exactly
this file. A missing, unreadable, altered-baseline or different ledger REFUSES the plan; it is never read as zero.

Starting balance (see BASELINE): eval19-5 as recorded in the committed evidence ledger, plus eval19-3, whose ledger is not in
the repository, entered as an ESTIMATE rounded up from the notes (about INR 86). Any other earlier Sarvam use that left no
record is not counted here; that is a known gap, stated in docs/sarvam.md.

New spend is appended to the same file by `SarvamSpend` (reserve before send, settle after). It becomes durable only when the
file is committed and pushed after the run; `check_remote` refuses to start when origin/main already holds spend this copy
lacks. Two sessions that both start before either pushes are NOT fully prevented by software; one real run at a time, on
Kish's go, and the lock below for one process on one copy.

Frozen files (`sarvam_adapter.py`, the old eval19 run scripts) are not edited. The old scripts still keep their own per-state-
directory ledgers; tests pin that nothing new may use `SarvamSpend` outside this module and the shim.
"""
import fcntl
import hashlib
import json
import math
import subprocess
from contextlib import contextmanager
from pathlib import Path

from . import sarvam_adapter_v2 as sa

ROOT = Path(__file__).resolve().parents[2]
TOTAL_CAP_INR = sa.CAP_INR                      # 10000, across all runs
LEDGER_PATH = ROOT / 'config' / 'sarvam_total_ledger.jsonl'
DEFAULT_REMOTE_REF = 'origin/main'
_FULL_REF = 'refs/remotes/'
_test_mode = False            # set only by `override`; production never sets it (a test pins that)

# Records the ledger must start with, byte for byte. Same shape `SarvamSpend` reads: a direct charge (kind settle, id null).
BASELINE = [
    {'kind': 'settle', 'id': None, 'seq': 1, 'model': 'eval19-5 (all Sarvam models)', 'cost_inr': 70.42633058,
     'basis': 'baseline_recorded: settled total of evidence/eval19-5/results/sarvam_spend.jsonl (436 calls)',
     'prompt_tokens': None, 'completion_tokens': None},
    {'kind': 'settle', 'id': None, 'seq': 2, 'model': 'eval19-3 (all Sarvam models)', 'cost_inr': 90.0,
     'basis': 'baseline_ESTIMATE: no ledger in the repository; the notes say about INR 86, rounded up. PROVISIONAL, '
              'replace with the real figure if the ledger is found',
     'prompt_tokens': None, 'completion_tokens': None},
]
BASELINE_SHA256 = '463b405ee246b85aea2d7f1f8856ecf9b7215429153fb6ee6a070f1fd50d3c1c'   # pinned by a test


class LedgerRefused(RuntimeError):
    """The Sarvam plan must not start. Never caught to mean zero spend."""


def baseline_lines(baseline=None):
    return [json.dumps(r, sort_keys=True) for r in (BASELINE if baseline is None else baseline)]


def seed(path, baseline=None):
    """Write a new ledger holding only the baseline. Refuses to overwrite a file that exists."""
    p = Path(path)
    if p.exists():
        raise FileExistsError(str(p))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(''.join(line + '\n' for line in baseline_lines(baseline)))


@contextmanager
def override(path, baseline):
    """TEST ONLY: point the module at another ledger and baseline for the duration. Nothing but tests may call it (pinned)."""
    global LEDGER_PATH, BASELINE, _test_mode
    old = LEDGER_PATH, BASELINE, _test_mode
    LEDGER_PATH, BASELINE, _test_mode = Path(path), list(baseline), True
    try:
        yield
    finally:
        LEDGER_PATH, BASELINE, _test_mode = old


def _read_lines(path):
    try:
        text = Path(path).read_text()
    except OSError as exc:
        raise LedgerRefused('the Sarvam ledger %s cannot be read (%s); a missing ledger is never zero spend' % (path, exc.__class__.__name__)) from exc
    return [ln for ln in text.splitlines() if ln.strip()]


def check_remote(path=None, ref=DEFAULT_REMOTE_REF, cwd=None, fetch=True):
    """Refuse unless the committed ledger at `ref` is the same as, or a prefix of, this copy. Fetches first, so a copy that is
    behind the remote is caught. Returns how many records this copy holds that the remote does not (not pushed yet)."""
    path = Path(path or LEDGER_PATH)
    cwd = cwd or path.parent
    try:
        top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=cwd, capture_output=True, text=True, timeout=30,
                             check=True).stdout.strip()
        rel = str(path.resolve().relative_to(Path(top).resolve()))
        if fetch:
            remote_name, _, branch = ref.partition('/')
            subprocess.run(['git', 'fetch', remote_name, branch], cwd=top, capture_output=True, text=True, timeout=120, check=True)
        full = ref if ref.startswith('refs/') else _FULL_REF + ref      # a local tag or branch named like the ref cannot shadow it
        remote = subprocess.run(['git', 'show', '%s:%s' % (full, rel)], cwd=top, capture_output=True, text=True, timeout=30,
                                check=True).stdout
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise LedgerRefused('cannot read the Sarvam ledger at %s: %s; refusing, not assuming zero' % (ref, exc.__class__.__name__)) from exc
    theirs = [ln for ln in remote.splitlines() if ln.strip()]
    ours = _read_lines(path)
    if ours[:len(theirs)] != theirs:
        raise LedgerRefused('%s holds Sarvam spend this copy does not (or the two diverge); update from it before any run' % ref)
    return len(ours) - len(theirs)


def _number(v, allow_zero=True):
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v < 1e9 and (v >= 0 if allow_zero else v > 0)
    except OverflowError:
        return False


def validate_records(lines):
    """Every record must be a known kind with finite, non-negative numbers; reserve ids unique; a settle names an open
    reservation or none. A record that could lower the total, hide spend or make a comparison always false refuses."""
    reserved, seen = set(), set()
    for ln in lines:
        try:
            rec = json.loads(ln, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
        except ValueError as exc:
            raise LedgerRefused('the Sarvam ledger has an unreadable record; refusing') from exc
        if not isinstance(rec, dict):
            raise LedgerRefused('the Sarvam ledger has a record that is not an object; refusing')
        kind, rid = rec.get('kind'), rec.get('id')
        if kind == 'reserve':
            if not (isinstance(rid, int) and not isinstance(rid, bool) and rid >= 1) or rid in seen or not _number(rec.get('worst_inr')):
                raise LedgerRefused('the Sarvam ledger has an invalid or repeated reservation; refusing')
            seen.add(rid)
            reserved.add(rid)
        elif kind == 'settle':
            if not _number(rec.get('cost_inr')) or not (rid is None or (isinstance(rid, int) and not isinstance(rid, bool) and rid in reserved)):
                raise LedgerRefused('the Sarvam ledger has an invalid settlement; refusing')
            reserved.discard(rid)
        else:
            raise LedgerRefused('the Sarvam ledger has a record of unknown kind; refusing')


def _other_stop_events(lines):
    return any(json.loads(ln).get('event') in sa.STOP_EVENTS and json.loads(ln).get('event') != 'cap_reached' for ln in lines)


class GuardedSpend:
    """Wraps the `SarvamSpend` of one shim. After `close()` (which also releases the file lock) it reserves nothing and
    settles nothing, so a closed shim can never be a second writer on the ledger. A call that was in flight keeps its
    reservation at the worst case, which is the safe direction."""

    def __init__(self, inner):
        self._inner, self.closed = inner, False

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def reserve(self, model, worst_inr):
        return None if self.closed else self._inner.reserve(model, worst_inr)

    def settle(self, *a, **k):
        if self.closed:
            raise LedgerRefused('this shim is closed; nothing is written to the Sarvam ledger')
        return self._inner.settle(*a, **k)

    def record(self, *a, **k):
        if self.closed:
            raise LedgerRefused('this shim is closed; nothing is written to the Sarvam ledger')
        return self._inner.record(*a, **k)

    def close(self):
        self.closed = True


class RefusingSpend:
    """The spend counter of a plan with no Sarvam model: nothing can ever be reserved."""
    cap_inr = 0.0
    spent_inr = 0.0
    exhausted = 'no_sarvam_model_in_plan'

    def reserve(self, model, worst_inr):
        return None

    def settle(self, *a, **k):
        raise LedgerRefused('no Sarvam spend can be settled for a plan without a Sarvam model')

    record = settle

    def close(self):
        pass


def open_total_spend(allowance_inr, *, path=None, remote_ref=DEFAULT_REMOTE_REF):
    """The `SarvamSpend` every Sarvam plan must use. `allowance_inr` is what THIS run may spend; the cap it enforces is
    min(10000, spent so far + allowance), so the total across all runs can never pass INR 10000. Refuses on anything wrong
    with the ledger. The remote check (fetch, then prefix test against origin/main) is on unless a test turned it off."""
    if path is not None and Path(path).resolve() != Path(LEDGER_PATH).resolve():
        raise LedgerRefused('Sarvam plans must use the project ledger %s, not %s' % (LEDGER_PATH, path))
    if not isinstance(allowance_inr, (int, float)) or isinstance(allowance_inr, bool) or not math.isfinite(allowance_inr) \
            or not 0 < allowance_inr <= TOTAL_CAP_INR:
        raise LedgerRefused('the run allowance must be above 0 and at most INR %s' % TOTAL_CAP_INR)
    lines = _read_lines(LEDGER_PATH)
    expected = baseline_lines()
    if lines[:len(expected)] != expected:
        raise LedgerRefused('the Sarvam ledger does not start with its pinned baseline; refusing')
    if not _test_mode and hashlib.sha256(''.join(x + '\n' for x in expected).encode()).hexdigest() != BASELINE_SHA256:
        raise LedgerRefused('the pinned baseline in this module was changed; refusing')
    validate_records(lines)
    if not _test_mode:
        if remote_ref != DEFAULT_REMOTE_REF:       # no way to turn the check off or aim it elsewhere in production
            raise LedgerRefused('the remote check is mandatory and fixed to %s' % DEFAULT_REMOTE_REF)
        check_remote(LEDGER_PATH, remote_ref)
    elif remote_ref and remote_ref != DEFAULT_REMOTE_REF:
        check_remote(LEDGER_PATH, remote_ref)
    try:
        start = sa.SarvamSpend(TOTAL_CAP_INR, str(LEDGER_PATH))
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        raise LedgerRefused('the Sarvam ledger cannot be added up; refusing') from exc
    if start.spent_inr >= TOTAL_CAP_INR:
        raise LedgerRefused('the INR %s total is used up (spent %.2f)' % (TOTAL_CAP_INR, start.spent_inr))
    spend = sa.SarvamSpend(min(TOTAL_CAP_INR, start.spent_inr + allowance_inr), str(LEDGER_PATH))
    if spend.exhausted == 'cap_reached' and not _other_stop_events(lines):
        spend.exhausted = None              # an earlier run used up ITS allowance; the total is checked above, other stops stay
    return GuardedSpend(spend)


def lock_total_ledger():
    """One process per copy of the ledger. Returns the open lock file; keep it referenced for the life of the shim."""
    lockfile = open(str(LEDGER_PATH) + '.lock', 'w')
    try:
        fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        lockfile.close()
        raise LedgerRefused('another process already uses the Sarvam ledger') from exc
    return lockfile


COMMITTED_LEDGER_PATH = Path(__file__).resolve().parents[2] / 'config' / 'sarvam_total_ledger.jsonl'


def using_test_ledger():
    """True when the ledger in use is a test's throwaway rather than the committed project ledger. The launch gate never passes on one."""
    return bool(_test_mode) or Path(LEDGER_PATH).resolve() != COMMITTED_LEDGER_PATH.resolve()


def committed_total_spent():
    """INR spent so far according to the COMMITTED ledger file (read only, whatever ledger a test has swapped in). The plan records this
    figure, so the run allowance is measured from a number that survives a crash and a restart."""
    return round(sa.SarvamSpend(TOTAL_CAP_INR, str(COMMITTED_LEDGER_PATH)).spent_inr, 6)


def price_table_hash():
    """Hash of the pinned Sarvam price table and GST factor. A price re-read is confirmed against this hash (read only)."""
    body = json.dumps({'prices': {k: list(v) for k, v in sorted(sa.PRICES_INR_PER_M.items())}, 'gst': sa.GST_FACTOR}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def status():
    spend = sa.SarvamSpend(TOTAL_CAP_INR, str(LEDGER_PATH))
    return {'ledger': str(LEDGER_PATH), 'spent_inr': round(spend.spent_inr, 6),
            'remaining_inr': round(TOTAL_CAP_INR - spend.spent_inr, 6), 'cap_inr': TOTAL_CAP_INR}


if __name__ == '__main__':
    print(json.dumps(status(), indent=1))
    print('After any run: commit and push config/sarvam_total_ledger.jsonl before the next run.')
