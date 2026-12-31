"""Closing a stale claim (the live run acad5deffe59 crashed and left its claim active): the claim goes to `stopped`, every record is kept, nothing else changes,
and a new run of another plan can then take the claim. No model call, no spend."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
import harness_claim_close as cc  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_run as run  # noqa: E402
from test_harness_bare_run import FREE, SMALL_PLAN, Env, Fake, make_run, queue_of  # noqa: E402


class TheClaimClose(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = Env(self.tmp.name)
        self.repo = self.env.clone()
        fake = Fake(self.repo, crash_at=3)                              # the runner dies: the claim stays active, three steps were pushed
        self.r1 = make_run(self.env, self.repo, fake, queue=queue_of(FREE[0]), plan=SMALL_PLAN)
        with self.assertRaises(RuntimeError):
            self.r1.run()
        self.rid = self.r1.state['run_id']
        self.fresh = self.env.clone()                                    # a fresh container: only what was pushed
        self.claim = lambda: json.loads(self.env.origin_file(run.CLAIM_REL))

    def tearDown(self):
        self.tmp.cleanup()

    def rel(self, name):
        return '%s/%s/%s' % (run.RUNS_REL, self.rid, name)

    def test_the_claim_starts_active_then_is_stopped_with_every_record_kept(self):
        self.assertEqual(self.claim()['status'], 'active')
        rows, ledger = self.env.origin_file(self.rel('rows.jsonl')), self.env.origin_file(run.LEDGER_REL if hasattr(run, 'LEDGER_REL') else 'config/sarvam_total_ledger.jsonl')
        old_epoch = self.claim()['epoch']
        out = cc.close_claim(self.fresh, self.rid, 'the runner crashed on a missing arm', container_gone=True)
        c = self.claim()
        self.assertEqual((c['status'], c['epoch'], c['run_id'], c['plan_sha256']), ('stopped', old_epoch + 1, self.rid, SMALL_PLAN['plan_sha256']))
        self.assertEqual(out['status'], 'stopped')
        self.assertEqual(self.env.origin_file(self.rel('rows.jsonl')), rows)                       # rows byte for byte
        self.assertEqual(self.env.origin_file('config/sarvam_total_ledger.jsonl'), ledger)         # the ledger is not touched
        st = json.loads(self.env.origin_file(self.rel('state.json')))
        self.assertEqual((st['status'], st['run_id']), ('stopped', self.rid))
        self.assertIn('missing arm', st['closed_note'])

    def test_it_refuses_without_the_owners_statement_a_reason_or_the_right_run_and_changes_nothing(self):
        before = self.env.origin_file(run.CLAIM_REL)
        for kw, run_id, reason in (({'container_gone': False}, self.rid, 'x'), ({'container_gone': None}, self.rid, 'x'), ({'container_gone': True}, self.rid, ''),
                                   ({'container_gone': True}, self.rid, 'y' * 301), ({'container_gone': True}, 'deadbeefdead', 'x'), ({'container_gone': True}, '../x', 'x'),
                                   ({'container_gone': True}, 12, 'x')):
            with self.assertRaises(cc.ClaimCloseError):
                cc.close_claim(self.fresh, run_id, reason, **kw)
        self.assertEqual(self.env.origin_file(run.CLAIM_REL), before)

    def test_a_claim_that_is_not_held_is_never_closed_twice(self):
        cc.close_claim(self.fresh, self.rid, 'once', container_gone=True)
        again = self.env.clone()
        with self.assertRaises(cc.ClaimCloseError):
            cc.close_claim(again, self.rid, 'twice', container_gone=True)
        self.assertEqual(self.claim()['epoch'], 2)

    def test_after_the_close_a_run_of_another_plan_can_take_the_claim_and_the_old_runs_records_stay(self):
        cc.close_claim(self.fresh, self.rid, 'owner decision', container_gone=True)
        newer = copy.deepcopy(SMALL_PLAN)
        newer['spend']['allowance_inr'] = 201
        newer['plan_sha256'] = bc.plan_hash(newer)
        clone = self.env.clone()
        r2 = make_run(self.env, clone, Fake(clone), queue=queue_of(FREE[0]), plan=newer)
        r2.run()
        self.assertNotEqual(self.claim()['run_id'], self.rid)
        self.assertEqual(self.claim()['status'], 'finished')
        self.assertEqual(json.loads(self.env.origin_file(self.rel('state.json')))['status'], 'stopped')       # the old run's records are still there

    def test_the_command_line_needs_takeover_and_prints_what_it_did(self):
        self.assertEqual(cc.main(['--run-id', self.rid, '--reason', 'x', '--repo', str(self.fresh)]), 2)
        self.assertEqual(self.claim()['status'], 'active')
        self.assertEqual(cc.main(['--run-id', self.rid, '--reason', 'x', '--takeover', '--repo', str(self.fresh)]), 0)
        self.assertEqual(self.claim()['status'], 'stopped')


if __name__ == '__main__':
    unittest.main()
