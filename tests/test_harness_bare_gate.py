"""The launch gate (issue #119): the facts the launch checks judge, the owner-go file, the plan's bound hashes and the price table hash.
No model call, no key value, no network (the ledger check does `git fetch` only when the real gate runs, which these tests avoid)."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_gate as gate

ROOT = Path(__file__).resolve().parents[1]
PLAN = json.loads((ROOT / 'evidence' / 'harness-bare-check' / 'plan.json').read_text())


class TheOwnerGoFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.plan = json.loads(json.dumps(PLAN))
        (self.dir / 'plan.json').write_text(json.dumps(self.plan))

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, content):
        (self.dir / 'go.json').write_text(content if isinstance(content, str) else json.dumps(content))
        return gate.go_valid(self.dir / 'go.json', self.dir / 'plan.json')

    def test_only_a_go_that_names_a_message_and_this_plan_counts(self):
        h = self.plan['plan_sha256']
        self.assertTrue(self.go({'message_id': 'cmsg_x', 'plan_sha256': h}))
        for bad in ({'plan_sha256': h}, {'message_id': '', 'plan_sha256': h}, {'message_id': '  ', 'plan_sha256': h},
                    {'message_id': 5, 'plan_sha256': h}, {'message_id': 'cmsg_x'}, {'message_id': 'cmsg_x', 'plan_sha256': 'f' * 64},
                    {'message_id': 'cmsg_x', 'plan_sha256': None}, [], 'not json', '', '[1]', 'null', '{"message_id": "a"'):
            self.assertFalse(self.go(bad), repr(bad))

    def test_a_missing_go_or_plan_is_not_a_go(self):
        self.assertFalse(gate.go_valid(self.dir / 'absent.json', self.dir / 'plan.json'))
        self.go({'message_id': 'a', 'plan_sha256': self.plan['plan_sha256']})
        self.assertFalse(gate.go_valid(self.dir / 'go.json', self.dir / 'absent_plan.json'))

    def test_a_plan_changed_after_the_go_voids_the_go(self):
        h = self.plan['plan_sha256']
        self.assertTrue(self.go({'message_id': 'a', 'plan_sha256': h}))
        changed = json.loads(json.dumps(self.plan))
        changed['spend']['allowance_inr'] = 2000                  # a bigger allowance with the old hash field left in place
        (self.dir / 'plan.json').write_text(json.dumps(changed))
        self.assertFalse(gate.go_valid(self.dir / 'go.json', self.dir / 'plan.json'))

    def test_a_go_file_that_git_tracks_is_never_a_go(self):
        """A tracked file would arrive with a merge, and a merge is not the owner's go."""
        h = self.plan['plan_sha256']
        self.go({'message_id': 'a', 'plan_sha256': h})
        with mock.patch.object(gate, '_tracked', return_value=True):
            self.assertFalse(gate.go_valid(self.dir / 'go.json', self.dir / 'plan.json'))
        with mock.patch.object(gate, '_tracked', return_value=False):
            self.assertTrue(gate.go_valid(self.dir / 'go.json', self.dir / 'plan.json'))

    def test_the_real_go_path_is_ignored_by_git_and_nothing_tracks_it(self):
        out = subprocess.run(['git', 'check-ignore', '-q', str(gate.GO.relative_to(ROOT))], cwd=ROOT)
        self.assertEqual(out.returncode, 0)
        self.assertFalse(gate._tracked(gate.GO))
        tracked = subprocess.run(['git', 'ls-files', 'evidence/harness-bare-check'], cwd=ROOT, capture_output=True, text=True).stdout
        self.assertNotIn('owner_go', tracked)

    def test_the_repository_holds_no_go_and_no_price_confirmation(self):
        self.assertFalse(gate.GO.exists())
        self.assertFalse(gate.CONFIRMATION.exists())

    def test_nothing_in_the_repository_writes_the_go_file(self):
        import ast
        for path in list((ROOT / 'src' / 'supplychainworld').glob('*.py')) + list((ROOT / 'scripts').glob('*.py')):
            text = path.read_text()
            if 'owner_go' not in text:
                continue
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Attribute) and node.attr in ('write_text', 'write_bytes'):
                    self.fail('%s writes a file and mentions the owner go' % path.name)
                if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'open' and len(node.args) > 1 \
                        and isinstance(node.args[1], ast.Constant) and any(c in str(node.args[1].value) for c in 'wax+'):
                    self.fail('%s opens a file for writing and mentions the owner go' % path.name)


class BoundHashes(unittest.TestCase):
    def test_the_plan_binds_the_rule_code_inputs_and_price_table_and_they_match_now(self):
        self.assertTrue(gate.bound_ok(PLAN))
        self.assertEqual(set(PLAN['bound']['rule_files_sha256']), set(gate.BOUND_FILES))

    def test_changing_any_bound_hash_or_input_fails_the_check(self):
        for mutate in (lambda p: p['bound']['rule_files_sha256'].update({gate.BOUND_FILES[0]: '0' * 64}),
                       lambda p: p['bound']['rule_files_sha256'].pop(gate.BOUND_FILES[1]),
                       lambda p: p['bound']['rule_files_sha256'].update({'extra.py': '0' * 64}),
                       lambda p: p['bound'].update(price_table_sha256='0' * 64),
                       lambda p: p['bound'].update(price_table_sha256=None),
                       lambda p: p['inputs'].update(dry_run_sha256='0' * 64),
                       lambda p: p['inputs'].update(eval19_5_reference_sha256='0' * 64),
                       lambda p: p.pop('bound'), lambda p: p.pop('inputs')):
            plan = json.loads(json.dumps(PLAN))
            mutate(plan)
            self.assertFalse(gate.bound_ok(plan))
        for bad in (None, {}, [], 'x', 5):
            self.assertFalse(gate.bound_ok(bad))

    def test_a_changed_price_table_fails_the_check(self):
        from supplychainworld import harness_sarvam_total as sat, sarvam_adapter_v2 as sa
        key = sorted(sa.PRICES_INR_PER_M)[0]
        with mock.patch.dict(sa.PRICES_INR_PER_M, {key: tuple(x + 1 for x in sa.PRICES_INR_PER_M[key])}):
            self.assertNotEqual(sat.price_table_hash(), PLAN['bound']['price_table_sha256'])
            self.assertFalse(gate.bound_ok(PLAN))

    def test_the_gate_never_passes_on_a_test_ledger(self):
        state = gate.gather({}, listing_fn=lambda: [])              # this suite runs on a throwaway ledger and makes no network call
        checks = {c['name']: c['ok'] for c in bc.launch_checks(state)}
        self.assertFalse(checks['ledger readable and current'])
        self.assertFalse(checks['one run at a time'])


class ThePlanIsTheOneOnMain(unittest.TestCase):
    def test_a_plan_that_differs_from_origin_main_by_content_is_not_committed(self):
        real = PLAN_TEXT = gate.PLAN.read_text()
        for shown, ok in ((PLAN_TEXT, True), (PLAN_TEXT.replace('200', '8000', 1), False), ('', False)):
            fake = subprocess.CompletedProcess([], 0, stdout=shown, stderr='')
            with mock.patch.object(gate, '_git', return_value=fake):
                self.assertEqual(gate._plan_equals_main(), ok)
        with mock.patch.object(gate, '_git', return_value=subprocess.CompletedProcess([], 128, stdout='', stderr='no such ref')):
            self.assertFalse(gate._plan_equals_main())              # origin/main not fetched: not committed, never assumed
        self.assertEqual(real, PLAN_TEXT)

    def test_the_files_that_enforce_the_money_and_key_rules_are_bound(self):
        for f in ('sarvam_adapter.py', 'sarvam_adapter_v2.py', 'llm_adapter.py', 'eval19.py', 'harness_pi_runner.py', 'harness_config.py', 'harness_model_shim.py',
                  'harness_live_transport.py', 'harness_bare_gate.py', 'harness_sarvam_total.py'):
            self.assertIn('src/supplychainworld/' + f, gate.BOUND_FILES)

    def test_the_plan_records_the_ledger_total_it_was_made_from_and_the_allowance_constant_holds(self):
        sp = PLAN['spend']
        self.assertGreaterEqual(sp['ledger_total_at_plan_inr'], 167.041461 - 1e-6)      # 160.43 before the stopped run 878b4e0c0956 spent INR 6.61: never below that
        self.assertAlmostEqual(sp['allowance_inr'], bc.MAX_RUN_ALLOWANCE_INR - sp['ledger_total_at_plan_inr'], places=5)    # the plan is made from the ledger of its day
        self.assertLessEqual(sp['allowance_inr'], bc.MAX_RUN_ALLOWANCE_INR)
        from supplychainworld import harness_sarvam_total as sat
        self.assertGreaterEqual(sat.committed_total_spent(), sp['ledger_total_at_plan_inr'])


class PriceTableHash(unittest.TestCase):
    def test_the_hash_is_stable_and_changes_with_any_price_or_the_tax_factor(self):
        from supplychainworld import harness_sarvam_total as sat, sarvam_adapter_v2 as sa
        h = sat.price_table_hash()
        self.assertEqual(h, sat.price_table_hash())
        self.assertRegex(h, r'^[0-9a-f]{64}$')
        key = sorted(sa.PRICES_INR_PER_M)[0]
        old = sa.PRICES_INR_PER_M[key]
        with mock.patch.dict(sa.PRICES_INR_PER_M, {key: tuple(x + 1 for x in old)}):
            self.assertNotEqual(sat.price_table_hash(), h)
        with mock.patch.object(sa, 'GST_FACTOR', sa.GST_FACTOR + 0.01):
            self.assertNotEqual(sat.price_table_hash(), h)


if __name__ == '__main__':
    unittest.main()
