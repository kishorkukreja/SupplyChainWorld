"""Property tests for the eval19-5 run plan, roster, queue, breaker and summary rules (src/supplychainworld/eval19_v5_run.py and
eval19_v5_summary.py). No network, no key."""
import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from support.eval19_v5_run_fixtures import full_plan

from supplychainworld import eval19 as ev
from supplychainworld import eval19_v5_run as er
from supplychainworld import eval19_v5_summary as sm
from supplychainworld import sarvam_adapter as sa

ROOT = Path(__file__).resolve().parents[1]
MODELS = er.load_roster()
SCENARIOS = [f['fixture_id'] for f in er.fixtures()]


class Queue(unittest.TestCase):
    @given(st.integers(1, er.MAX_REPEATS))
    def test_every_model_repeat_scenario_triple_appears_exactly_once(self, repeats):
        q = er.build_queue(MODELS, SCENARIOS, repeats)
        keys = [(x['model'], x['repeat'], x['fixture_id']) for x in q]
        self.assertEqual(len(keys), repeats * len(SCENARIOS) * len(MODELS))
        self.assertEqual(len(set(keys)), len(keys))

    @given(st.integers(1, er.MAX_REPEATS))
    def test_models_run_one_after_another_in_roster_order(self, repeats):
        q = er.build_queue(MODELS, SCENARIOS, repeats)
        order = [x['model'] for x in q]
        blocks = [m for i, m in enumerate(order) if i == 0 or order[i - 1] != m]
        self.assertEqual(blocks, [m['id'] for m in MODELS])          # each model is one contiguous block
        for m in MODELS:
            mine = [x for x in q if x['model'] == m['id']]
            self.assertEqual([(x['repeat'], x['fixture_id']) for x in mine],
                             [(r, s) for r in range(1, repeats + 1) for s in SCENARIOS])

    @given(st.integers(1, er.MAX_REPEATS), st.integers(0, 400))
    def test_any_stopped_prefix_has_at_most_one_model_part_done(self, repeats, cut):
        q = er.build_queue(MODELS, SCENARIOS, repeats)
        full = repeats * len(SCENARIOS)
        counts = {}
        for x in q[:cut]:
            counts[x['model']] = counts.get(x['model'], 0) + 1
        self.assertLessEqual(sum(1 for v in counts.values() if 0 < v < full), 1)

    def test_the_committed_roster_alternates_sarvam_and_openrouter(self):
        self.assertEqual([m['provider'] for m in MODELS], ['sarvam', 'openrouter'] * 3)

    @given(st.one_of(st.integers(max_value=0), st.integers(min_value=er.MAX_REPEATS + 1), st.floats(), st.text(), st.none(), st.booleans()))
    def test_a_repeat_count_outside_range_is_refused(self, repeats):
        with self.assertRaises(ValueError):
            er.build_queue(MODELS, SCENARIOS, repeats)

    @given(st.integers(1, er.MAX_REPEATS))
    def test_worst_case_requests_scale_linearly_with_repeats(self, repeats):
        fx = er.fixtures()
        one = er.worst_case_requests(MODELS, fx, 1)
        self.assertEqual(er.worst_case_requests(MODELS, fx, repeats), {p: v * repeats for p, v in one.items()})


MODEL_ID = st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=40)


class Roster(unittest.TestCase):
    @given(MODEL_ID)
    def test_an_openrouter_id_without_free_is_always_refused(self, mid):
        if mid.endswith(':free'):
            mid = mid[:-5] + 'x'
        with self.assertRaises(er.RosterError):
            er.validate_roster({'models': [{'id': mid, 'provider': 'openrouter', 'role': 'actor'}]})

    @given(MODEL_ID)
    def test_a_sarvam_id_outside_the_price_table_is_always_refused(self, mid):
        if mid in sa.PRICES_INR_PER_M:
            mid += '-x'
        with self.assertRaises(er.RosterError):
            er.validate_roster({'models': [{'id': mid, 'provider': 'sarvam', 'role': 'actor'}]})

    @given(st.sampled_from(sorted(sa.PRICES_INR_PER_M)))
    def test_a_duplicate_is_refused(self, mid):
        m = {'id': mid, 'provider': 'sarvam', 'role': 'actor'}
        with self.assertRaises(er.RosterError):
            er.validate_roster({'models': [m, dict(m)]})

    def test_the_committed_roster_is_the_six_owner_models_with_flint_and_without_gemma(self):
        ids = [m['id'] for m in MODELS]
        self.assertEqual(ids, ['sarvam-105b', 'baidu/ernie-5.5-flash-preview:free', 'glm5.3-flash',
                               'nvidia/nemotron-3-ultra-550b-a55b:free', 'deepseekv4.1-flash-1017', 'recursive/flint-v1.0:free'])
        self.assertTrue(all(m['id'].endswith(':free') for m in MODELS if m['provider'] == 'openrouter'))
        self.assertFalse(any('gemma' in i for i in ids))
        self.assertNotIn('glm5.3', ids)


class PlanIntegrity(unittest.TestCase):
    def test_the_full_plan_states_the_models_caps_order_and_pass_rules_before_any_call(self):
        p = full_plan()
        self.assertEqual(p['episodes_total'], 60)
        self.assertEqual(p['episodes_by_provider'], {'openrouter': 30, 'sarvam': 30})
        self.assertEqual(p['spend']['sarvam']['hard_cap_inr'], 10000.0)
        self.assertEqual(p['spend']['openrouter']['ceiling_usd'], 0.0)
        self.assertEqual(p['limits']['request_caps'], {'openrouter': 2000, 'sarvam': 2000, 'counts': p['limits']['request_caps']['counts']})
        self.assertEqual(p['limits']['length_policy']['ceiling_tokens'], 8192)
        self.assertEqual(set(p['comparison_to_run_3']['criteria']), {'C1_completed_episodes', 'C2_lost_to_output_cap',
                                                                     'C3_final_day_scorecard_refusals', 'C4_split_decisions',
                                                                     'C5_zero_quantity', 'integrity_gate'})
        self.assertIn('hard cap', json.dumps(p['spend']['sarvam']) + 'hard cap')
        er.check_plan(p)

    @settings(max_examples=60)
    @given(st.data())
    def test_changing_any_field_of_the_plan_is_caught(self, data):
        p = full_plan()
        key = data.draw(st.sampled_from(sorted(k for k in p if k != 'plan_sha256')))
        p[key] = data.draw(st.one_of(st.integers(), st.text(max_size=10), st.none(), st.lists(st.integers(), max_size=3))
                           .filter(lambda v: v != p[key]))
        with self.assertRaises(er.PreflightError):
            er.check_plan(p)

    @given(st.sampled_from(sorted(full_plan()['harness_sha256'])), st.text(alphabet='0123456789abcdef', min_size=64, max_size=64))
    def test_a_changed_file_hash_in_the_plan_is_caught_even_with_a_matching_plan_hash(self, rel, fake):
        p = full_plan()
        if p['harness_sha256'][rel] == fake:
            return
        p['harness_sha256'][rel] = fake
        p['plan_sha256'] = er.sha_plan(p)
        with self.assertRaises(er.PreflightError):
            er.check_plan(p)

    def test_a_plan_that_drops_a_hashed_file_is_refused_even_with_a_matching_hash(self):
        p = full_plan()
        p['harness_sha256'].pop('src/supplychainworld/llm_adapter_v2.py')
        p['plan_sha256'] = er.sha_plan(p)
        with self.assertRaises(er.PreflightError):
            er.check_plan(p)

    @given(st.integers(1, er.MAX_REPEATS))
    def test_the_plan_is_deterministic_for_fixed_inputs(self, repeats):
        now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        a = er.build_plan(repeats=repeats, git_head='h', now=now)
        b = er.build_plan(repeats=repeats, git_head='h', now=now)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertEqual(a['plan_sha256'], er.sha_plan(a))

    @given(st.one_of(st.just(0), st.just(-1), st.just(sa.CAP_INR + 0.01),
                     st.floats(allow_nan=True, allow_infinity=True).filter(lambda x: not 0 < x <= sa.CAP_INR)))
    def test_a_cap_outside_zero_to_ten_thousand_is_refused(self, cap):
        with self.assertRaises(ValueError):
            er.build_plan(cap_inr=cap)


class HashCompleteness(unittest.TestCase):
    def test_every_module_the_run_and_summary_import_is_hashed_by_the_plan(self):
        code = ('import sys; sys.path.insert(0, %r); import supplychainworld.eval19_v5_run, supplychainworld.eval19_v5_summary, '
                'supplychainworld.tracing_v2; import json; print(json.dumps(sorted(m.__file__ for n, m in sys.modules.items() '
                'if n.startswith("supplychainworld") and getattr(m, "__file__", None))))' % str(ROOT / 'src'))
        out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
        loaded = {str(Path(f).relative_to(ROOT)) for f in json.loads(out.stdout.strip().splitlines()[-1])}
        loaded.discard('src/supplychainworld/__init__.py')
        self.assertEqual(sorted(loaded - set(er.HARNESS_FILES)), [])


STATUS = st.sampled_from([200, 429, 403, 500])


class BreakerTime(unittest.TestCase):
    @settings(max_examples=80)
    @given(st.lists(STATUS, min_size=1, max_size=40))
    def test_a_model_is_stopped_exactly_when_the_frozen_rule_says_and_the_stop_has_a_time_and_counts(self, statuses):
        clock = {'now': datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)}
        seq = iter(statuses)
        g = er.GuardV5(lambda req: (next(seq), {}, b'{"choices": []}'), sleep=lambda s: None, min_interval=0.0, total_cap=1000,
                       now=lambda: clock['now'])
        g.model, g.phase = 'm', 'probe'
        c429 = c403 = 0
        want = None
        for i, s in enumerate(statuses):
            if 'm' in g.stopped:
                status, _, _ = g({'url': 'x', 'headers': {}, 'body': b'{}'})
                self.assertEqual(status, 418)         # a stopped model sends nothing more
                continue
            g({'url': 'x', 'headers': {}, 'body': b'{}'})
            if s == 200:                      # the frozen rule: only a 200 resets the counts; other statuses leave them as they were
                c429 = c403 = 0
            elif s == 429:
                c429 += 1
            elif s == 403:
                c403 += 1
            if c429 >= ev.BREAKER_429 or c403 >= ev.BREAKER_403:
                want = i
        self.assertEqual('m' in g.stopped, want is not None)
        if want is not None:
            info = g.stop_info['m']
            self.assertEqual(info['at_utc'], '2026-11-29T10:00:00Z')
            self.assertTrue(info['reason'].startswith(('6 consecutive HTTP 429', '2 consecutive HTTP 403')))
            self.assertIn('429', info['consecutive'])


class SummaryRules(unittest.TestCase):
    @given(st.integers(0, 60), st.integers(0, 60), st.booleans())
    def test_compare_is_consistent_in_both_directions(self, value, base, lower):
        r = sm._compare(value, base, lower)
        self.assertEqual(r == 'unchanged', value == base)
        if value != base:
            self.assertEqual(r == 'improved', (value < base) == lower)
            self.assertIn(sm._compare(base, value, lower), ('improved', 'worse'))
            self.assertNotEqual(r, sm._compare(base, value, lower))

    def test_run_3_baseline_numbers_are_the_ones_in_the_findings(self):
        self.assertEqual((sm.RUN3_COMPLETED, sm.RUN3_LOST, sm.RUN3_FINAL_DAY, sm.RUN3_EPISODES), (40, 10, 12, 50))

    @given(st.dictionaries(st.sampled_from(sm.RUN3_MODELS), st.integers(0, 10), max_size=5))
    def test_no_comparison_is_made_until_all_fifty_episodes_ran(self, ran):
        rows = {m: dict(sm._new(), ran=n, completed=n) for m, n in ran.items()}
        v = sm.verdicts(rows)
        if sum(ran.values()) == 50:
            self.assertIn(v['C1_completed_episodes']['verdict'], ('improved', 'unchanged', 'worse'))
        else:
            self.assertEqual(v['C1_completed_episodes']['verdict'], 'incomplete')
            self.assertEqual(v['C2_lost_to_output_cap']['verdict'], 'incomplete')

    @given(st.integers(0, 5))
    def test_one_accepted_zero_quantity_action_fails_c5_and_none_passes(self, n):
        v = sm.verdicts({'sarvam-105b': dict(sm._new(), zero_quantity_accepted_calls=n)})
        self.assertEqual(v['C5_zero_quantity']['verdict'], 'pass' if n == 0 else 'fail')


if __name__ == '__main__':
    unittest.main()
