"""Issue #174: the small test's plan and wiring. Plan properties (hypothesis over the queue builder and the world), pins of the committed plan, the
profile mapping, and one episode of each arm through real stock Pi and the independent checker with a scripted stand-in (no model call, no key, no network).
Says nothing about model ability."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
import harness_benchmark_episode as bee  # noqa: E402
import harness_benchmark_plan as bp  # noqa: E402
import harness_benchmark_run as run  # noqa: E402
import harness_benchmark_small_plan as sp  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from test_harness_benchmark_episode import FIXTURE, MODEL, PROVIDER, advancing_edge, route  # noqa: E402
from test_harness_pi_runtime import need_pi  # noqa: E402
from supplychainworld import world_mcp_v9 as w9  # noqa: E402

PLAN = json.loads((ROOT / 'evidence' / 'harness-bare-check' / sp.PLAN_FILE).read_text())


class ThePlan(unittest.TestCase):
    def test_the_committed_plan_is_what_the_builder_makes_from_the_ledger_it_recorded(self):
        fresh = sp.build(ledger_total=PLAN['spend']['ledger_total_at_plan_inr'])
        self.assertEqual(fresh['plan_sha256'], PLAN['plan_sha256'])
        self.assertEqual(bc.plan_hash(PLAN), PLAN['plan_sha256'])

    def test_the_document_quotes_the_hash_and_says_nothing_was_run(self):
        doc = sp.DOC.read_text()
        self.assertIn(PLAN['plan_sha256'], doc)
        self.assertIn('No model has been called', doc)
        self.assertEqual(doc, sp.plan_document(PLAN))

    def test_the_scope_is_two_models_four_cases_two_repeats_no_extension_and_harbor_only(self):
        self.assertEqual([m['id'] for m in PLAN['models']], list(sp.MODEL_IDS))
        self.assertEqual(PLAN['repeats'], 2)
        self.assertNotIn(sp.LEFT_OUT, PLAN['world']['fixtures'])
        self.assertEqual(len(PLAN['world']['fixtures']), 4)
        self.assertIn(PLAN['world']['probe_fixture'], PLAN['world']['fixtures'])
        self.assertEqual(PLAN['extension']['queue'], [])
        self.assertEqual(PLAN['route'], 'harbor')
        self.assertEqual(PLAN['queue_length'], 2 * (1 + 4 * 2 * 2))
        self.assertNotIn(sp.LEFT_OUT, json.dumps(PLAN['queue']))

    def test_the_full_arm_is_the_plan_first_profile_and_the_config_hashes_are_the_profiles_own(self):
        self.assertEqual(PLAN['world_key'], 'v0.9s')
        self.assertEqual(PLAN['arm_profiles'], {'pi_bare': 'pi_bare_v9', 'full_v3': 'full_v4_v9'})
        for p in hb.PROFILE_ORDER:
            self.assertEqual(PLAN['profiles'][p]['config_sha256'], bee.profile_config_hash(p, 'v0.9s'))
        self.assertNotEqual(bee.profile_config_hash('full_v3', 'v0.9s'), bee.profile_config_hash('full_v3', 'v0.9'))
        self.assertEqual(bee.profile_config_hash('pi_bare', 'v0.9s'), bee.profile_config_hash('pi_bare', 'v0.9'))

    def test_the_cost_is_stated_with_the_measured_factor_and_the_ceiling_is_said_not_to_be_enforced(self):
        e = PLAN['estimate']
        self.assertEqual(PLAN['small_test']['full_cost_factor'], 2.3)
        self.assertLessEqual(e['range_sarvam_inr'][1], PLAN['small_test']['stated_ceiling_inr'])
        self.assertLess(e['range_sarvam_inr'][0], e['expected_sarvam_inr'])
        self.assertIn('nothing of its own', PLAN['small_test']['ceiling_enforced_by'])
        self.assertEqual(e['extension_extra_inr']['central'], 0.0)

    def test_the_launch_script_lists_the_plan_and_reads_the_world_from_it(self):
        self.assertEqual(run.SMALL_PLAN_NAME, sp.PLAN_FILE)
        self.assertEqual(run.SMALL_PLAN_DOC, sp.DOC_FILE)
        self.assertIn(sp.PLAN_FILE, run.register_plan())
        self.assertEqual(gate.plan_path({gate.PLAN_ENV: sp.PLAN_FILE}).name, sp.PLAN_FILE)
        self.assertEqual(gate.doc_path({gate.PLAN_ENV: sp.PLAN_FILE}), sp.DOC)

    def test_the_benchmark_files_the_plan_binds_still_hash_to_the_plan(self):
        self.assertTrue(bp.bench_bound_ok(PLAN))
        self.assertIn('scripts/harness_benchmark_small_plan.py', PLAN['bound']['benchmark_files_sha256'])
        self.assertIn('harness/pi/manager/decisions_s01_v2.json', PLAN['bound']['benchmark_files_sha256'])


class TheQueue(unittest.TestCase):
    @settings(max_examples=40, deadline=None, derandomize=True)
    @given(st.integers(1, 4), st.integers(1, 3), st.booleans())
    def test_every_cell_has_both_arms_once_and_the_order_alternates_by_repeat(self, n_fixtures, repeats, probe):
        w = sp.small_world()
        w = dict(w, fixtures=w['fixtures'][:n_fixtures], horizon_days={f: w['horizon_days'][f] for f in w['fixtures'][:n_fixtures]})
        w['probe_fixture'] = w['fixtures'][0]
        q = hb.build_queue(w, sp.models(), repeats, probe=probe)
        eps = [s for s in q if s['kind'] == 'episode']
        self.assertEqual(len(eps), len(sp.MODEL_IDS) * n_fixtures * repeats * 2)
        cells = {}
        for s in eps:
            cells.setdefault((s['model'], s['fixture_id'], s['repeat']), []).append(s['arm'])
        self.assertTrue(all(sorted(v) == sorted(hb.PROFILE_ORDER) for v in cells.values()))
        self.assertEqual(len([s for s in q if s['kind'] == 'probe']), len(sp.MODEL_IDS) if probe else 0)
        self.assertTrue(all(s['arm'] == hb.BASELINE for s in q if s['kind'] == 'probe'))
        for (m, f, r), arms in cells.items():
            self.assertEqual(arms[0], hb.PROFILE_ORDER[0] if r % 2 == 1 else hb.PROFILE_ORDER[1])

    def test_an_unknown_world_key_is_refused_by_the_profile_lookup(self):
        with self.assertRaises(bc.BareCheckError):
            bee.profile_name('full_v3', 'v0.9x')
        with self.assertRaises(bc.BareCheckError):
            bee.profile_name('full_v9', 'v0.9s')


@need_pi
class ThroughPi(unittest.TestCase):
    def episode(self, profile):
        support.fresh_ledger(160.43)
        seen = []
        inner = advancing_edge(w9.fixture_by_id(FIXTURE)['horizon_days'])

        def edge(req):
            seen.append(req)
            return inner(req)
        with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
            res = bee.run_profile_episode(profile, FIXTURE, MODEL, PROVIDER, world='v0.9s', fixtures=[FIXTURE], workdir=root, ledger_dir=ledger, **route(profile, edge))
        return res, seen

    @staticmethod
    def first_text(seen):
        first = json.loads(seen[0]['body'])['messages'][1]['content']
        return first if isinstance(first, str) else ''.join(c.get('text', '') for c in first)

    def test_the_full_arm_runs_plan_first_stepwise_and_plain_pi_is_unchanged(self):
        full, seen_full = self.episode('full_v3')
        plain, seen_plain = self.episode('pi_bare')
        for res in (full, plain):
            g = res['grade']
            self.assertIsNone(res['stop'], res['stop'])
            self.assertTrue(g['completed'] and g['verifier_feasible'] and g['replay_reproduced'])
            self.assertEqual(g['observation_leaks'], [])
        self.assertTrue(full['manager']['stepwise'])
        self.assertEqual(full['manager']['stop'], 'complete')
        text = self.first_text(seen_full)
        self.assertTrue(text.startswith('The plant is open. First observation:'))
        self.assertIn('Before the first action, write a short plan', text)
        self.assertIn('one decision at a time', text)
        self.assertIsNone(plain['manager'])
        self.assertNotIn('Before the first action', self.first_text(seen_plain))
        self.assertLessEqual(plain['requests'], 5 + 1)        # at most one request after the last advance


if __name__ == '__main__':
    unittest.main()
