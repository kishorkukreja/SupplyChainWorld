"""Issue #107: INR 10000 is a TOTAL across all runs, kept in one committed project ledger (harness_sarvam_total).

Property tests (the total never passes 10000 over any sequence of runs and restarts), fuzz tests (damaged or missing ledgers
refuse and never read as zero), integration through the shim (two runs in a row, a fresh environment, a run that crosses the
remaining total) and pins (the committed baseline, who may touch Sarvam spend). No real call, no key.
"""
import ast
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_model_shim as hm
from supplychainworld import harness_sarvam_total as sat
from supplychainworld import sarvam_adapter as sa
from test_harness_model_shim import Edge, SARVAM, make, post

ROOT = Path(__file__).resolve().parents[1]


def real_baseline_lines():
    return [json.dumps(r, sort_keys=True) for r in support.REAL_BASELINE]


class CommittedBaseline(unittest.TestCase):
    def test_the_committed_ledger_starts_with_the_pinned_baseline(self):
        lines = [ln for ln in support.REAL_LEDGER.read_text().splitlines() if ln.strip()]
        self.assertEqual(lines[:2], real_baseline_lines())
        self.assertEqual(hashlib.sha256(''.join(x + '\n' for x in real_baseline_lines()).encode()).hexdigest(),
                         sat.BASELINE_SHA256)

    def test_the_recorded_part_matches_the_committed_eval19_5_ledger(self):
        spend = sa.SarvamSpend(10000, str(ROOT / 'evidence' / 'eval19-5' / 'results' / 'sarvam_spend.jsonl'))
        self.assertEqual(spend.reserved, {})
        self.assertAlmostEqual(spend.settled_inr, support.REAL_BASELINE[0]['cost_inr'], places=6)

    def test_the_estimate_is_labelled_and_rounded_up_from_86(self):
        est = support.REAL_BASELINE[1]
        self.assertIn('ESTIMATE', est['basis'])
        self.assertGreaterEqual(est['cost_inr'], 86)
        self.assertLess(est['cost_inr'], 100)

    def test_the_starting_balance(self):
        total = sum(r['cost_inr'] for r in support.REAL_BASELINE)
        self.assertAlmostEqual(total, 160.42633058, places=6)
        self.assertEqual(sat.TOTAL_CAP_INR, 10000)

    def test_a_fresh_checkout_has_the_ledger_so_it_does_not_start_from_zero(self):
        with tempfile.TemporaryDirectory() as d:                  # a new container: only committed files exist
            copy = Path(d) / 'sarvam_total_ledger.jsonl'
            shutil.copy(support.REAL_LEDGER, copy)
            with sat.override(copy, support.REAL_BASELINE):
                spend = sat.open_total_spend(100)
                self.assertGreaterEqual(spend.spent_inr, 160.426)
                self.assertAlmostEqual(spend.cap_inr, spend.spent_inr + 100)


class Refusals(unittest.TestCase):
    def refuses(self, mutate):
        path = support.fresh_ledger(baseline_inr=160.43)
        with sat.override(path, sat.BASELINE):
            mutate(path)
            with self.assertRaises(sat.LedgerRefused):
                sat.open_total_spend(10)
            plan = hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}])
            edge = Edge()
            with tempfile.TemporaryDirectory() as d, self.assertRaises(sat.LedgerRefused):
                hm.ModelShim(plan, {'sarvam': edge}, keys={'sarvam': 'k'}, min_interval=0, sleep=lambda s: None, ledger_dir=d)
            self.assertEqual(edge.requests, [])

    def test_missing_ledger(self):
        self.refuses(lambda p: p.unlink())

    def test_empty_or_zeroed_or_truncated_baseline(self):
        self.refuses(lambda p: p.write_text(''))
        self.refuses(lambda p: p.write_text(p.read_text().replace('160.43', '0.0')))
        self.refuses(lambda p: p.write_text(p.read_text().splitlines()[0][:-1] + '\n'))

    def test_unreadable_or_garbage(self):
        def as_dir(p):
            p.unlink()
            p.mkdir()
        self.refuses(as_dir)
        self.refuses(lambda p: p.write_text(p.read_text() + 'not json\n'))
        self.refuses(lambda p: p.write_text(p.read_text() + '[1]\n'))
        self.refuses(lambda p: p.write_text(p.read_text() + json.dumps({'kind': 'other'}) + '\n'))

    def test_a_different_ledger_path_is_refused(self):
        path = support.fresh_ledger(baseline_inr=1)
        with self.assertRaises(sat.LedgerRefused):
            sat.open_total_spend(10, path=str(path) + '.copy')

    @given(st.one_of(st.none(), st.booleans(), st.integers(-5, 20000), st.floats(allow_nan=True), st.text(max_size=3)))
    def test_a_nonsense_allowance_is_refused(self, allowance):
        support.fresh_ledger()
        ok = isinstance(allowance, (int, float)) and not isinstance(allowance, bool) and 0 < allowance <= 10000
        if ok:
            sat.open_total_spend(allowance)
        else:
            with self.assertRaises(sat.LedgerRefused):
                sat.open_total_spend(allowance)

    def test_the_total_used_up_refuses(self):
        support.fresh_ledger(baseline_inr=10000)
        with self.assertRaises(sat.LedgerRefused):
            sat.open_total_spend(5)

    def test_two_processes_on_one_ledger_are_refused(self):
        support.fresh_ledger()
        first = sat.lock_total_ledger()
        with self.assertRaises(sat.LedgerRefused):
            sat.lock_total_ledger()
        first.close()
        sat.lock_total_ledger().close()


class RunsInARow(unittest.TestCase):
    def run_once(self, baseline_calls=3, **kw):
        shim, eo, es = make(keep_ledger=True, **kw)
        for _ in range(baseline_calls):
            post(shim, SARVAM[0])
        spent = shim.spend.spent_inr
        shim.close()
        return spent

    def test_the_second_run_starts_from_the_spend_of_the_first(self):
        support.fresh_ledger(baseline_inr=160.43)
        a = self.run_once()
        b = self.run_once()
        self.assertGreater(a, 160.43)
        self.assertGreater(b, a)                  # it did not start again from the baseline

    def test_a_fresh_environment_with_the_same_committed_ledger_continues_the_count(self):
        path = support.fresh_ledger(baseline_inr=160.43)
        after_first = self.run_once()
        with tempfile.TemporaryDirectory() as d:  # new container: the pushed ledger is all it has
            copy = Path(d) / path.name
            shutil.copy(path, copy)
            with sat.override(copy, sat.BASELINE):
                spend = sat.open_total_spend(10)
                self.assertAlmostEqual(spend.spent_inr, after_first)

    def test_a_run_that_would_cross_the_remaining_total_is_refused_and_never_passes_it(self):
        from test_harness_model_shim import TOOL_CALL, reply
        support.fresh_ledger(baseline_inr=9999.8)                  # INR 0.2 left in the total
        big = Edge(lambda req, n: reply(calls=TOOL_CALL, usage={'prompt_tokens': 3000, 'completion_tokens': 60}))
        shim, eo, es = make(keep_ledger=True, edge_sa=big)
        statuses = [post(shim, SARVAM[0])[0] for _ in range(60)]
        self.assertLessEqual(shim.spend.spent_inr, 10000)
        self.assertIn(200, statuses)                               # the first calls fit
        self.assertIn(402, statuses)                               # then the total says no
        self.assertEqual(len(big.requests), len([s for s in statuses if s != 402]))      # refused calls were never sent
        self.assertEqual(statuses[statuses.index(402):], [402] * (len(statuses) - statuses.index(402)))
        shim.close()

    def test_when_nothing_is_left_no_run_starts(self):
        support.fresh_ledger(baseline_inr=10000)
        with self.assertRaises(sat.LedgerRefused):
            sat.open_total_spend(1)

    @settings(max_examples=25, deadline=None)
    @given(st.floats(0.0, 9999.9), st.lists(st.tuples(st.floats(0.001, 10000), st.integers(0, 6)), min_size=1, max_size=4))
    def test_over_any_runs_and_restarts_the_total_never_passes_10000(self, start, runs):
        support.fresh_ledger(baseline_inr=start)
        for allowance, calls in runs:
            plan = hm.Plan([{'id': SARVAM[0], 'provider': 'sarvam'}], cap_inr=allowance)
            with tempfile.TemporaryDirectory() as d:
                try:
                    shim = hm.ModelShim(plan, {'sarvam': Edge()}, keys={'sarvam': 'k'}, min_interval=0, sleep=lambda s: None,
                                        ledger_dir=d)
                except sat.LedgerRefused:
                    continue
                for _ in range(calls):
                    post(shim, SARVAM[0])
                shim.close()
        total = sa.SarvamSpend(10000, str(sat.LEDGER_PATH)).spent_inr
        self.assertLessEqual(total, 10000 + 1e-9)


class RemoteCheck(unittest.TestCase):
    def repo(self):
        d = tempfile.mkdtemp(dir=support._SCRATCH.name)
        git = lambda *a, cwd=d: subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True, text=True)   # noqa: E731
        remote = Path(d) / 'remote.git'
        work = Path(d) / 'work'
        git('init', '--bare', '-b', 'main', str(remote))
        git('clone', str(remote), str(work))
        git('config', 'user.email', 't@example.com', cwd=work)
        git('config', 'user.name', 't', cwd=work)
        ledger = work / 'config' / 'sarvam_total_ledger.jsonl'
        sat.seed(ledger, [])
        git('add', '.', cwd=work)
        git('commit', '-m', 'ledger', cwd=work)
        git('push', 'origin', 'HEAD:main', cwd=work)
        git('fetch', 'origin', cwd=work)
        return git, work, ledger

    def test_same_or_ahead_passes_and_remote_ahead_or_diverged_refuses(self):
        git, work, ledger = self.repo()
        self.assertEqual(sat.check_remote(ledger, 'origin/main'), 0)
        ledger.write_text(ledger.read_text() + json.dumps({'kind': 'settle', 'id': None, 'cost_inr': 1}) + '\n')
        self.assertEqual(sat.check_remote(ledger, 'origin/main'), 1)          # local spend not pushed yet: allowed, counted
        git('add', '.', cwd=work)
        git('commit', '-m', 'spend', cwd=work)
        git('push', 'origin', 'HEAD:main', cwd=work)
        git('fetch', 'origin', cwd=work)
        stale = ledger.read_text()
        ledger.write_text('')                                                  # a copy that lacks what the remote holds
        with self.assertRaises(sat.LedgerRefused):
            sat.check_remote(ledger, 'origin/main')
        ledger.write_text(stale.replace('"cost_inr": 1', '"cost_inr": 2'))     # diverged
        with self.assertRaises(sat.LedgerRefused):
            sat.check_remote(ledger, 'origin/main')

    def test_no_git_or_no_such_ref_refuses(self):
        support.fresh_ledger()
        with self.assertRaises(sat.LedgerRefused):
            sat.check_remote(sat.LEDGER_PATH, 'origin/main')
        git, work, ledger = self.repo()
        with self.assertRaises(sat.LedgerRefused):
            sat.check_remote(ledger, 'origin/no-such-branch')


class WhoMayTouchSarvamSpend(unittest.TestCase):
    """The old run scripts are frozen and keep their own per-run ledgers (they cannot be edited, so they cannot be stopped from
    here). This pin means no NEW code can start spending outside the project ledger without this test being changed."""
    FROZEN_OLD = {'eval19_v3_run.py', 'eval19_v5.py', 'eval19_v5_run.py', 'llm_adapter_v2.py', 'sarvam_adapter.py'}
    ALLOWED_NEW = {'harness_model_shim.py', 'harness_sarvam_total.py'}

    def test_only_listed_modules_name_the_spend_classes(self):
        found = set()
        for py in list((ROOT / 'src' / 'supplychainworld').glob('*.py')) + list((ROOT / 'scripts').glob('*.py')):
            tree = ast.parse(py.read_text())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Attribute) and node.attr in ('SarvamSpend', 'SarvamTransport')) or \
                        (isinstance(node, ast.Name) and node.id in ('SarvamSpend', 'SarvamTransport')):
                    found.add(py.name)
        self.assertEqual(found - self.FROZEN_OLD - self.ALLOWED_NEW, set(), 'new code touches Sarvam spend outside the project ledger')

    def test_the_new_modules_never_make_their_own_ledger(self):
        shim = (ROOT / 'src' / 'supplychainworld' / 'harness_model_shim.py').read_text()
        self.assertNotIn('SarvamSpend(', shim.replace('sa.SarvamSpend(plan.cap_inr)', ''))
        for py in (ROOT / 'src' / 'supplychainworld').glob('*.py'):
            if py.name != 'harness_sarvam_total.py':
                self.assertNotIn('.override(', py.read_text(), py.name)        # the test-only switch is never used in production

    def test_the_wording_says_total_everywhere_it_is_stated(self):
        for name in ('CLAUDE.md', 'docs/sarvam.md'):
            text = (ROOT / name).read_text()
            self.assertIn('in total across all runs', text, name)
            self.assertNotIn('INR 10000 per run', text, name)


if __name__ == '__main__':
    unittest.main()
