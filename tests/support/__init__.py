"""Shared test infrastructure. See docs/testing.md.

Importing this package registers and loads the Hypothesis profile, so a test
module only needs `import support` (or any `from support... import ...`).
"""
from . import profiles  # noqa: F401  (side effect: registers and loads the profile)

# No test may touch the real project Sarvam ledger (issue #107). Importing `support` points the module at a throwaway ledger
# with no baseline; a test that needs the real file reads REAL_LEDGER (read only). `fresh_ledger` makes another throwaway.
import tempfile as _tempfile
from pathlib import Path as _Path

from supplychainworld import harness_sarvam_total as _sat

REAL_LEDGER = _sat.LEDGER_PATH
REAL_BASELINE = list(_sat.BASELINE)
_SCRATCH = _tempfile.TemporaryDirectory(prefix='scw-sarvam-test-')


def fresh_ledger(baseline_inr=0.0):
    """A new throwaway project ledger, made current. Returns its path. baseline_inr 0 means an empty baseline."""
    d = _tempfile.mkdtemp(prefix='ledger-', dir=_SCRATCH.name)
    baseline = [{'kind': 'settle', 'id': None, 'seq': 1, 'model': 'test baseline', 'cost_inr': baseline_inr,
                 'basis': 'test', 'prompt_tokens': None, 'completion_tokens': None}] if baseline_inr else []
    path = _Path(d) / 'sarvam_total_ledger.jsonl'
    _sat.seed(path, baseline)
    _sat.LEDGER_PATH, _sat.BASELINE, _sat._test_mode = path, baseline, True
    return path


fresh_ledger()
