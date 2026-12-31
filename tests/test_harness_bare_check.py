"""The Pi bare check plan: rules as properties, malformed input as fuzz, launch checks, the committed plan files, and a real-Pi dry run.

No model call, no key, no network. The dry run uses real Pi 1.12.0, the real shim and the real S01 v0.7 world with a mock model edge
(needs Node and harness/pi/node_modules; skips without them unless SCW_REQUIRE_PI=1).
"""
import ast
import copy
import itertools
import json
import math
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_bare_check as bc
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import harness_bare_plan as plan_script  # noqa: E402
import harness_bare_reference as ref_script  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
REF = plan_script.reference_rows()
PI = [dict(r, zero_quantity_accepted=0) for r in REF]          # the reference played as Pi rows: every Pi row states its zero-quantity count
FEW = settings(max_examples=6, deadline=None)
GOOD = {'plan': {'committed': True, 'hash_matches': True, 'bound_matches': True, 'expected_sarvam_inr': 76.0, 'allowance_inr': 9839.57,
                   'ledger_total_at_plan_inr': 160.43, 'probe_first': True,
                   'providers': ['openrouter', 'sarvam']},
        'models_free': {'checked': True, 'problems': []},
        'prices': {'confirmation_present': True, 'table_hash_matches': True, 'confirmed_age_days': 1.0},
        'ledger': {'opens': True, 'in_sync_with_origin_main': True, 'stop_events': 0, 'clean_worktree': True, 'remaining_inr': 9839.5,
                   'spent_inr': 160.5},
        'keys': {'SARVAM_API_KEY': True, 'OPENROUTER_API_KEY': True}, 'run': {'other_run_active': False, 'owner_go_present': True},
        'pi': {'version': '1.12.0', 'pinned_version': '1.12.0'}}
PROBE_OK = {'accepted_actions': 10, 'refused_by_shim': 0, 'leaks': 0, 'feasible': True, 'replay': True, 'provider_stopped': False,
            'cut_replies': 0, 'translated': 0, 'spent_inr': 1.3, 'harness_error': False, 'completed': True}


class Queue(unittest.TestCase):
    def test_each_model_fixture_repeat_once_and_the_probe_first(self):
        q = bc.build_queue()
        self.assertEqual(len(q), len(bc.MODELS) * (1 + bc.REPEATS * len(bc.FIXTURES)))
        keys = [(s['model'], s['fixture_id'], s['repeat'], s['kind']) for s in q]
        self.assertEqual(len(keys), len(set(keys)))
        for m in bc.MODELS:
            mine = [s for s in q if s['model'] == m['id']]
            self.assertEqual(mine[0]['kind'], 'probe')
            self.assertEqual([s['kind'] for s in mine[1:]], ['episode'] * 10)
            self.assertEqual({(s['fixture_id'], s['repeat']) for s in mine[1:]}, {(f, r) for f in bc.FIXTURES for r in (1, 2)})
        self.assertEqual([s['model'] for s in q if s['kind'] == 'probe'], [m['id'] for m in bc.MODELS])   # models in order, never interleaved
        order = [s['model'] for s in q]
        self.assertEqual(order, sorted(order, key=lambda mid: [m['id'] for m in bc.MODELS].index(mid)))

    def test_the_models_are_the_eval19_5_roster_minus_ernie_plus_intellect_in_ernies_place(self):
        # ernie's free slug is no longer listed on OpenRouter (checked 2026-12-30), so it cannot run at $0; Intellect 4 free replaces it and has no eval19-5 rows
        roster = json.loads((ROOT / 'config' / 'eval19_v5_roster.json').read_text())['models']
        expect = [(m['id'], m['provider']) for m in roster]
        expect = [('prime-intellect/intellect-4:free', 'openrouter') if m[0].startswith('baidu/ernie') else m for m in expect]
        self.assertEqual([(m['id'], m['provider']) for m in bc.MODELS], expect)

    def test_the_request_cap_is_six_a_day(self):
        self.assertEqual(bc.episode_request_cap('s07-sudden-5d'), 30)
        self.assertEqual(bc.episode_request_cap('s07-alt-cheaper-10d'), 60)


class ProbeRule(unittest.TestCase):
    def test_a_clean_probe_passes(self):
        for provider in ('sarvam', 'openrouter'):
            self.assertEqual(bc.probe_verdict(PROBE_OK, provider), ('pass', []))

    @given(st.sampled_from(['accepted_actions', 'refused_by_shim', 'leaks', 'feasible', 'replay', 'provider_stopped', 'cut_replies']),
           st.sampled_from(['sarvam', 'openrouter']))
    def test_each_single_fault_stops_a_pass(self, field, provider):
        bad = {'accepted_actions': 2, 'refused_by_shim': 1, 'leaks': 1, 'feasible': False, 'replay': False, 'provider_stopped': True,
               'cut_replies': 2}[field]
        verdict, reasons = bc.probe_verdict(dict(PROBE_OK, **{field: bad}), provider)
        self.assertNotEqual(verdict, 'pass')
        self.assertTrue(reasons)

    def test_a_sarvam_probe_with_no_priced_call_fails_and_a_free_one_does_not_need_it(self):
        self.assertEqual(bc.probe_verdict(dict(PROBE_OK, spent_inr=0), 'sarvam')[0], 'exclude')
        self.assertEqual(bc.probe_verdict(dict(PROBE_OK, spent_inr=0), 'openrouter')[0], 'pass')

    def test_only_a_free_model_that_did_nothing_gets_the_translation_retry(self):
        silent = dict(PROBE_OK, accepted_actions=0)
        self.assertEqual(bc.probe_verdict(silent, 'openrouter')[0], 'retry_translated')
        self.assertEqual(bc.probe_verdict(silent, 'sarvam')[0], 'exclude')
        self.assertEqual(bc.probe_verdict(dict(silent, translated=3), 'openrouter')[0], 'exclude')          # already tried
        self.assertEqual(bc.probe_verdict(dict(silent, provider_stopped=True), 'openrouter')[0], 'exclude')

    @given(st.dictionaries(st.text(max_size=8), st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True), st.text(max_size=5)),
                           max_size=10), st.text(max_size=8))
    def test_garbage_is_rejected_cleanly(self, result, provider):
        try:
            bc.probe_verdict(result, provider)
        except bc.BareCheckError:
            pass

    def test_nan_negative_and_bool_counts_are_refused(self):
        for bad in (float('nan'), -1, True):
            with self.assertRaises(bc.BareCheckError):
                bc.probe_verdict(dict(PROBE_OK, accepted_actions=bad), 'sarvam')


def shifted(rows, factor):
    out = copy.deepcopy(rows)
    for r in out:
        if r['scored']:
            r['metrics']['net_cost'] = r['metrics']['net_cost'] * factor + 5
    return out


class DecideProperties(unittest.TestCase):
    def test_the_reference_against_itself_is_consistent(self):
        res = bc.decide(REF, PI)
        self.assertEqual(res['verdict'], 'consistent', res)
        self.assertGreaterEqual(res['cells'], bc.MIN_CELLS)

    @settings(max_examples=25, deadline=None)
    @given(st.integers(min_value=0, max_value=10 ** 6))
    def test_row_order_does_not_change_the_result(self, seed):
        pi = list(PI)
        random.Random(seed).shuffle(pi)
        ref = list(REF)
        random.Random(seed + 1).shuffle(ref)
        self.assertEqual(bc.decide(ref, pi), bc.decide(REF, PI))

    @settings(max_examples=25, deadline=None)
    @given(st.integers(min_value=0, max_value=59), st.sampled_from(['feasible', 'replay', 'leaks', 'zero']))
    def test_an_integrity_failure_is_always_invalid(self, index, fault):
        pi = copy.deepcopy(PI)
        scored = [r for r in pi if r['scored']]
        r = scored[index % len(scored)]
        if fault == 'feasible':
            r['feasible'] = False
        elif fault == 'replay':
            r['replay'] = False
        elif fault == 'leaks':
            r['leaks'] = 1
        else:
            r['zero_quantity_accepted'] = 1
        res = bc.decide(REF, pi)
        self.assertEqual(res['verdict'], 'invalid')
        self.assertTrue(res['reasons'])

    def test_more_than_the_limit_of_harness_losses_is_invalid_and_the_limit_itself_is_not(self):
        pi = copy.deepcopy(PI)
        for r in pi[:bc.HARNESS_LOSS_LIMIT]:
            r['harness_loss'] = True
        self.assertNotEqual(bc.decide(REF, pi)['verdict'], 'invalid')
        pi[bc.HARNESS_LOSS_LIMIT]['harness_loss'] = True
        self.assertEqual(bc.decide(REF, pi)['verdict'], 'invalid')

    def test_too_few_cells_is_incomplete_not_consistent(self):
        res = bc.decide(REF, [r for r in PI if r['model'] == 'sarvam-105b'])
        self.assertEqual(res['verdict'], 'incomplete')

    @FEW
    @given(st.floats(min_value=2.0, max_value=6.0))
    def test_a_large_cost_shift_is_flagged(self, factor):
        res = bc.decide(REF, shifted(PI, factor))
        self.assertEqual(res['verdict'], 'flagged', res)
        self.assertTrue(any(line.startswith('net_cost') for line in res['reasons']))

    def test_losing_many_episodes_is_flagged_by_the_completion_screen(self):
        pi = copy.deepcopy(PI)
        for r in pi[:15]:
            r['completed'], r['scored'], r['metrics'] = False, False, None
        res = bc.decide(REF, pi)
        self.assertEqual(res['verdict'], 'flagged')
        self.assertTrue(any(line.startswith('completed episodes') for line in res['reasons']))

    def test_a_better_pi_is_not_flagged_by_the_completion_screen(self):
        ref = copy.deepcopy(REF)
        for r in ref[:15]:
            r['completed'], r['scored'], r['metrics'] = False, False, None
        res = bc.decide(ref, PI)
        self.assertFalse(any(line.startswith('completed episodes') for line in res['reasons']))

    def test_restricting_to_models_ignores_the_others(self):
        sar = [m['id'] for m in bc.MODELS if m['provider'] == 'sarvam']
        pi = [r for r in PI if r['model'] in sar]
        self.assertEqual(bc.decide(REF, pi, models=sar)['models'], sar)

    def test_the_rule_never_reads_pi_data_to_set_its_scales(self):
        a = bc.reference_scales(REF)
        self.assertTrue(all(v >= 1.0 for v in a.values()))
        pi = shifted(PI, 1.0)                                              # every scored net cost up by exactly 5
        res = bc.decide(REF, pi)
        cells = {}
        for r in REF:
            if r['scored']:
                cells.setdefault((r['model'], r['fixture_id']), None)
        want = sum(5 / a[(f, 'net_cost')] for (_, f) in cells) / len(cells)
        self.assertAlmostEqual(res['tests']['net_cost']['mean_relative_difference'], want, places=3)

    def test_the_false_alarm_rate_is_deterministic_and_matches_the_plan(self):
        r = bc.split_half_flag_rate(REF, trials=40)
        self.assertEqual(r, bc.split_half_flag_rate(REF, trials=40))
        self.assertGreater(r['trials'], 0)
        self.assertLess(r['rate'], 0.5)


def ref_like(draw_completed, n=60):
    return None


class DecideFuzz(unittest.TestCase):
    junk = st.recursive(st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=6)),
                        lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(st.text(max_size=6), c, max_size=4)), max_leaves=12)

    @given(junk, junk)
    def test_garbage_is_rejected_cleanly(self, a, b):
        try:
            bc.decide(a, b)
        except bc.BareCheckError:
            pass

    @FEW
    @given(st.sampled_from(['metrics', 'invalid_actions', 'completed', 'fixture_id', 'repeat', 'scored']),
           st.sampled_from([None, float('nan'), float('inf'), -5, 'x', True]))
    def test_one_corrupt_field_in_one_row_is_rejected_cleanly(self, field, bad):
        pi = copy.deepcopy(PI)
        scored = next(r for r in pi if r['scored'])
        scored[field] = bad
        try:
            res = bc.decide(REF, pi)
            self.assertIn(res['verdict'], ('invalid', 'incomplete', 'flagged', 'consistent'))      # a harmless change may still be valid input
        except bc.BareCheckError:
            pass

    def test_a_missing_field_is_rejected(self):
        pi = copy.deepcopy(PI)
        del pi[0]['feasible']
        with self.assertRaises(bc.BareCheckError):
            bc.decide(REF, pi)

    def test_a_bad_input_changes_nothing(self):
        before = copy.deepcopy(REF)
        with self.assertRaises(bc.BareCheckError):
            bc.decide(REF, [{'bad': 1}])
        self.assertEqual(REF, before)


class Statistics(unittest.TestCase):
    @given(st.lists(st.integers(min_value=-5, max_value=5), min_size=0, max_size=9))
    def test_the_exact_sign_flip_equals_brute_force(self, diffs):
        nz = [d for d in diffs if d]
        if not nz:
            self.assertEqual(bc.signflip_p(diffs), 1.0)
            return
        obs = abs(sum(nz))
        hits = sum(1 for signs in itertools.product((1, -1), repeat=len(nz)) if abs(sum(s * d for s, d in zip(signs, nz))) >= obs)
        self.assertAlmostEqual(bc.signflip_p(diffs), hits / 2 ** len(nz))

    @given(st.lists(st.floats(min_value=-10, max_value=10, allow_nan=False), min_size=0, max_size=30))
    def test_the_sign_flip_p_is_a_probability_and_is_deterministic(self, diffs):
        p = bc.signflip_p(diffs)
        self.assertTrue(0 < p <= 1)
        self.assertEqual(p, bc.signflip_p(diffs))

    @given(st.integers(0, 12), st.integers(0, 12), st.integers(0, 12))
    def test_fisher_is_a_probability_and_rises_with_more_pi_completions(self, x_pi, extra, x_ref):
        n = 12
        x_pi = min(x_pi, n)
        p = bc.fisher_one_sided_worse(x_pi, n, x_ref, n)
        self.assertTrue(0 < p <= 1.0000001)
        if x_pi + 1 <= n:
            self.assertLessEqual(p, bc.fisher_one_sided_worse(x_pi + 1, n, x_ref, n) + 1e-12)
        self.assertAlmostEqual(bc.fisher_one_sided_worse(n, n, x_ref, n), 1.0)

    def test_fisher_matches_a_hand_worked_case(self):
        # 3 of 5 against 5 of 5: P(X <= 3) with 8 completed among 10, hypergeometric lower tail = 1 - P(X >= 4)
        total = math.comb(10, 8)
        expect = sum(math.comb(5, i) * math.comb(5, 8 - i) for i in range(0, 4)) / total
        self.assertAlmostEqual(bc.fisher_one_sided_worse(3, 5, 5, 5), expect)

    def test_the_normal_quantile_is_accurate_and_symmetric(self):
        self.assertAlmostEqual(bc._z(0.975), 1.959964, places=5)
        self.assertAlmostEqual(bc._z(0.8), 0.841621, places=5)
        for p in (0.01, 0.3, 0.7, 0.99):
            self.assertAlmostEqual(bc._z(p), -bc._z(1 - p), places=7)

    def test_the_detectable_drop_shrinks_with_more_episodes(self):
        a, b = bc.fisher_detectable_drop(30, 30, 0.9), bc.fisher_detectable_drop(60, 60, 0.9)
        self.assertGreater(a, b)
        self.assertEqual(bc.fisher_detectable_drop(60, 60, 0.98), 0.12)           # the number the plan quotes

    def test_the_detectable_shift_scales_with_noise_and_cells(self):
        self.assertAlmostEqual(bc.detectable_shift(1.0, 30) * 2, bc.detectable_shift(2.0, 30))
        self.assertLess(bc.detectable_shift(1.0, 120), bc.detectable_shift(1.0, 30))

    def test_the_prompt_projection_uses_measured_steps_then_the_measured_growth(self):
        self.assertEqual(bc.project_prompt_bytes([100, 110, 120], 2), 210)
        self.assertEqual(bc.project_prompt_bytes([100, 110, 120], 5), 100 + 110 + 120 + 130 + 140)
        with self.assertRaises(bc.BareCheckError):
            bc.project_prompt_bytes([], 3)

    def test_the_bytes_per_token_is_the_median_ratio(self):
        self.assertAlmostEqual(bc.calibrate_bytes_per_token({'a': 400, 'b': 900, 'c': 1000}, {'a': 100, 'b': 200, 'c': 250}), 4.0)
        with self.assertRaises(bc.BareCheckError):
            bc.calibrate_bytes_per_token({'a': 400}, {})


class Allowance(unittest.TestCase):
    @given(st.integers(min_value=0, max_value=9_999_999_999).map(lambda n: n / 1e6))
    def test_the_allowance_is_everything_left_of_the_total_when_the_plan_was_made(self, recorded):
        a = bc.allowance_for(recorded)
        self.assertEqual(a, round(bc.MAX_RUN_ALLOWANCE_INR - recorded, 6))
        self.assertGreater(a, 0)
        self.assertEqual(round(recorded + a, 6), bc.MAX_RUN_ALLOWANCE_INR)       # recorded total plus allowance is the total, never more

    def test_there_is_no_limit_of_the_runs_own_only_the_total(self):
        self.assertEqual(bc.MAX_RUN_ALLOWANCE_INR, 10000)

    def test_garbage_is_refused(self):
        for bad in (float('nan'), -1, float('inf'), 'x', None, True, 10000, 10000.01, 1e12):
            with self.assertRaises(bc.BareCheckError):
                bc.allowance_for(bad)

    def test_the_plans_allowance_fits_the_remaining_total(self):
        plan = json.loads((CHECK / 'plan.json').read_text())
        sys.path.insert(0, str(ROOT / 'src'))
        from supplychainworld import harness_sarvam_total as sat
        remaining = sat.TOTAL_CAP_INR - sat.status()['spent_inr'] if sat.LEDGER_PATH.exists() else 0
        real = support.REAL_BASELINE
        spent = sum(json.loads(line)['cost_inr'] for line in real) if real and isinstance(real[0], str) else 160.43
        self.assertLessEqual(plan['spend']['allowance_inr'], sat.TOTAL_CAP_INR - spent)
        self.assertGreater(remaining, 0)


class LaunchChecks(unittest.TestCase):
    def test_a_good_state_passes_every_check(self):
        self.assertTrue(all(c['ok'] for c in bc.launch_checks(GOOD)))

    @given(st.sampled_from([('plan', 'committed'), ('plan', 'hash_matches'), ('plan', 'probe_first'), ('prices', 'confirmation_present'),
                            ('prices', 'table_hash_matches'), ('prices', 'confirmed_age_days'), ('ledger', 'opens'),
                            ('ledger', 'in_sync_with_origin_main'), ('ledger', 'stop_events'), ('ledger', 'clean_worktree'),
                            ('ledger', 'spent_inr'), ('keys', 'SARVAM_API_KEY'), ('keys', 'OPENROUTER_API_KEY'),
                            ('run', 'other_run_active'), ('run', 'owner_go_present'), ('pi', 'version')]),
           st.sampled_from(['missing', 'wrong']))
    def test_one_missing_or_wrong_fact_always_fails_a_check(self, path, how):
        state = copy.deepcopy(GOOD)
        if how == 'missing':
            del state[path[0]][path[1]]
        else:
            cur = state[path[0]][path[1]]
            state[path[0]][path[1]] = (not cur) if isinstance(cur, bool) else (99 if path[1] in ('stop_events', 'confirmed_age_days') else 'x')
        self.assertFalse(all(c['ok'] for c in bc.launch_checks(state)), path)

    def test_an_old_price_confirmation_fails(self):
        s = copy.deepcopy(GOOD)
        s['prices']['confirmed_age_days'] = 3.5
        self.assertFalse(next(c for c in bc.launch_checks(s) if c['name'].startswith('price'))['ok'])

    def test_an_allowance_above_the_remaining_total_fails(self):
        s = copy.deepcopy(GOOD)
        s['plan']['allowance_inr'] = 10000
        self.assertFalse(next(c for c in bc.launch_checks(s) if c['name'].startswith('allowance'))['ok'])

    @given(st.one_of(st.none(), st.integers(), st.text(max_size=5), st.lists(st.integers(), max_size=3)))
    def test_a_state_that_is_not_a_dict_is_rejected(self, state):
        with self.assertRaises(bc.BareCheckError):
            bc.launch_checks(state)

    @given(st.dictionaries(st.text(max_size=5), st.one_of(st.none(), st.integers(), st.text(max_size=4), st.dictionaries(st.text(max_size=4), st.integers(), max_size=3)), max_size=6))
    def test_any_dict_gives_a_list_of_failures_never_a_crash(self, state):
        out = bc.launch_checks(state)
        self.assertFalse(all(c['ok'] for c in out))


class LaunchScript(unittest.TestCase):
    def test_the_script_never_prints_a_key_value_and_is_not_ready_without_the_go(self):
        secrets = {'SARVAM_API_KEY': 'sk-sarvam-SECRETVALUE-1234567890', 'OPENROUTER_API_KEY': 'sk-or-v1-SECRETVALUE-0987654321'}
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'), **secrets)
        out = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'harness_bare_launch_check.py')], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=120)
        text = out.stdout + out.stderr
        for v in secrets.values():
            self.assertNotIn(v, text)
            self.assertNotIn(v[:12], text)
        self.assertEqual(out.returncode, 1)                                # no price confirmation and no owner go exist in the repository
        self.assertIn('NOT ready'.upper(), text.upper())
        keys_line = next(line for line in text.splitlines() if line.split()[1:3] == ['present', 'by'] or 'keys present' in line)
        self.assertTrue(keys_line.startswith('ok'))                         # both keys set by name in this child's environment

    def test_no_confirmation_or_go_file_is_committed(self):
        self.assertFalse((CHECK / 'price_table_confirmation.json').exists())
        self.assertFalse((CHECK / 'owner_go.json').exists())


class PlanFiles(unittest.TestCase):
    def test_the_committed_plan_equals_what_the_code_builds(self):
        plan = json.loads((CHECK / 'plan.json').read_text())             # the ledger moves on after a plan is made: rebuild from the total the plan recorded
        self.assertEqual(plan, plan_script.build(ledger_total=plan['spend']['ledger_total_at_plan_inr']))

    def test_the_plan_hash_is_its_own_content_and_the_doc_quotes_it(self):
        plan = json.loads((CHECK / 'plan.json').read_text())
        self.assertEqual(plan['plan_sha256'], bc.plan_hash(plan))
        self.assertIn(plan['plan_sha256'], (ROOT / 'docs' / 'harness-bare-check-plan.md').read_text())

    def test_changing_any_field_changes_the_hash(self):
        plan = json.loads((CHECK / 'plan.json').read_text())
        for key in ('spend', 'rule', 'queue', 'stops', 'models'):
            other = copy.deepcopy(plan)
            other[key] = 'changed'
            self.assertNotEqual(bc.plan_hash(other), plan['plan_sha256'], key)

    def test_the_reference_table_equals_what_the_evidence_gives(self):
        self.assertEqual(json.loads((CHECK / 'eval19_5_reference.json').read_text()), ref_script.build())

    def test_the_plan_numbers_the_document_quotes(self):
        plan = json.loads((CHECK / 'plan.json').read_text())
        doc = (ROOT / 'docs' / 'harness-bare-check-plan.md').read_text()
        self.assertEqual(plan['queue_length'], 66)
        self.assertEqual(plan['spend']['allowance_inr'], round(10000 - plan['spend']['ledger_total_at_plan_inr'], 6))
        self.assertIn('INR 76', doc)
        self.assertIn('no limit of its own', doc)
        self.assertIn('the INR 200 limit is removed', doc)
        self.assertEqual(plan['limits_of_two_repeats']['completion_screen']['smallest_detectable_drop_in_completion_rate'], 0.14)      # 50 against 50: five models have eval19-5 rows
        self.assertIn('18.5 percent', doc)
        self.assertEqual(plan['limits_of_two_repeats']['split_half_false_alarm']['rate'], 0.185)

    def test_the_dry_run_evidence_is_clean_and_complete(self):
        dry = json.loads((CHECK / 'dry_run.json').read_text())
        self.assertEqual(len(dry['episodes']), len(bc.MODELS) * len(bc.FIXTURES))
        for e in dry['episodes']:
            self.assertTrue(e['completed'] and e['feasible'] and e['replay'] and not e['leaks'] and not e['stop'], e['model'])

    def test_the_estimate_is_the_sum_of_its_parts_and_above_nothing_for_free_models(self):
        est = json.loads((CHECK / 'plan.json').read_text())['estimate']
        total = sum(v['inr_probe_est'] + v['inr_full_set_est'] for v in est['per_model'].values())
        self.assertAlmostEqual(total, est['expected_sarvam_inr_probes_plus_full'], delta=0.2)
        for m in bc.MODELS:
            if m['provider'] == 'openrouter':
                self.assertEqual(est['per_model'][m['id']]['inr_full_set_est'], 0.0)

    def test_the_plan_names_no_key_or_credential(self):
        text = (CHECK / 'plan.json').read_text() + (ROOT / 'docs' / 'harness-bare-check-plan.md').read_text()
        for needle in ('sk-', 'Bearer ', 'api_key"'):
            self.assertNotIn(needle, text)


class Independence(unittest.TestCase):
    def test_the_rules_module_imports_only_the_standard_library(self):
        tree = ast.parse((ROOT / 'src' / 'supplychainworld' / 'harness_bare_check.py').read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, 'a relative import of project code')
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]
                for n in names:
                    self.assertIn(n.split('.')[0], {'hashlib', 'json', 'math', 'random'}, n)


@need_pi
class DryRunEndToEnd(unittest.TestCase):
    def test_a_sarvam_episode_shim_has_no_money_cap_of_its_own_only_what_is_left_of_the_run(self):
        from unittest import mock
        import support as sup
        from supplychainworld import harness_model_shim as hm
        seen = []
        real = hm.Plan

        def spy(*a, **k):
            seen.append(k.get('cap_inr'))
            return real(*a, **k)

        with mock.patch.object(hm, 'Plan', side_effect=spy):
            self.dry.one('sarvam-105b', 'sarvam', 's07-sudden-5d')
        self.assertEqual(len(seen), 1)
        self.assertGreater(seen[0], 100)                    # the old INR 10 limit of an episode is gone: it gets what is left of the run
        self.assertFalse(hasattr(bc, 'EPISODE_CAP_INR'))

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tests' / 'support'))
        import bare_dry_run
        import harness_bare_episode
        cls.dry, cls.ep = bare_dry_run, harness_bare_episode

    def test_an_episode_matches_the_committed_dry_run(self):
        res = self.dry.one('sarvam-105b', 'sarvam', 's07-sudden-5d')
        committed = next(e for e in json.loads((CHECK / 'dry_run.json').read_text())['episodes']
                         if e['model'] == 'sarvam-105b' and e['fixture_id'] == 's07-sudden-5d')
        self.assertEqual(res['requests'], committed['requests'])
        self.assertTrue(res['grade']['completed'] and res['grade']['verifier_feasible'] and res['grade']['replay_reproduced'])
        for a, b in zip(res['request_bytes'], committed['request_bytes']):
            self.assertLess(abs(a - b), 300)                    # only the temporary directory's path differs between machines

    def test_pi_keeps_no_key_and_the_shim_holds_the_only_one(self):
        res = self.dry.one('sarvam-105b', 'sarvam', 's07-sudden-5d')
        self.assertNotIn('mock-key-held-by-python', json.dumps(res))

    def test_the_per_episode_request_cap_stops_the_episode_and_says_so(self):
        res = self.dry.one('sarvam-105b', 'sarvam', 's07-sudden-5d', request_cap=3)
        self.assertEqual(res['requests'], 3)
        self.assertTrue(res['stop'].startswith('not_sent'))
        self.assertFalse(res['grade']['completed'])
        facts = self.ep.probe_facts(res)
        self.assertEqual(bc.probe_verdict(facts, 'sarvam')[0], 'exclude')
        row = self.ep.row_for_decide(res, 1)
        self.assertFalse(row['harness_loss'])                                  # the plan's own cap is not a harness fault

    def test_a_tiny_allowance_stops_before_the_cap_is_passed(self):
        res = self.dry.one('sarvam-105b', 'sarvam', 's07-sudden-5d', allowance=0.5)
        a = res['accounting']['sarvam']
        self.assertLessEqual(a['inr_spent'], a['inr_cap'] + 1e-9)
        self.assertLess(res['inr_this_episode'], 0.5 + 1e-9)
        self.assertTrue(res['stop'].startswith('not_sent'))

    def test_a_clean_probe_gives_a_pass_and_a_row_the_rule_accepts(self):
        res = self.dry.one('glm5.3-flash', 'sarvam', 's07-sudden-5d')
        self.assertEqual(bc.probe_verdict(self.ep.probe_facts(res), 'sarvam')[0], 'pass')
        row = self.ep.row_for_decide(res, 0)
        self.assertTrue(row['scored'] and row['feasible'] and row['replay'])

    def test_text_replies_without_translation_do_nothing_and_with_it_the_whole_episode_runs(self):
        silent = self.dry.one('recursive/flint-v1.0:free', 'openrouter', 's07-sudden-5d', as_text=True)
        self.assertEqual(silent['grade']['attempts'], 0)
        self.assertEqual(bc.probe_verdict(self.ep.probe_facts(silent), 'openrouter')[0], 'retry_translated')
        spoken = self.dry.one('recursive/flint-v1.0:free', 'openrouter', 's07-sudden-5d', as_text=True, translation='json_in_text')
        self.assertTrue(spoken['grade']['completed'] and spoken['grade']['verifier_feasible'])
        self.assertEqual(spoken['accounting']['openrouter']['translated'], spoken['grade']['attempts'])
        self.assertEqual(bc.probe_verdict(self.ep.probe_facts(spoken), 'openrouter')[0], 'pass')

    def test_an_openrouter_episode_spends_no_inr_and_reports_no_usd(self):
        res = self.dry.one('prime-intellect/intellect-4:free', 'openrouter', 's07-warned-delayed-10d')
        self.assertEqual(res['inr_this_episode'], 0.0)
        self.assertEqual(res['accounting']['openrouter']['usd_reported'], 0.0)
        self.assertTrue(res['grade']['completed'])

    def test_the_throwaway_ledger_never_touches_the_committed_one(self):
        before = (ROOT / 'config' / 'sarvam_total_ledger.jsonl').read_bytes()
        self.dry.one('deepseekv4.1-flash-1017', 'sarvam', 's07-sudden-5d')
        self.assertEqual((ROOT / 'config' / 'sarvam_total_ledger.jsonl').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()


class RunLevelBudget(unittest.TestCase):
    """The allowance belongs to the run, not to each episode (found by the reviewer: a fresh shim per episode reset the cap)."""

    @FEW
    @given(allowance=st.floats(min_value=0.01, max_value=10000, allow_nan=False), start=st.floats(min_value=0, max_value=9000, allow_nan=False),
           spent=st.lists(st.floats(min_value=0, max_value=500, allow_nan=False), max_size=8))
    def test_what_the_episodes_may_spend_never_adds_up_past_the_allowance(self, allowance, start, spent):
        b = bc.RunBudget(allowance, start)
        total = 0.0
        for s_ in spent:
            left = b.episode_allowance(start + total)
            self.assertGreaterEqual(left, 0)
            total += min(s_, left)                              # an episode can spend at most what it was given (the shim's cap)
            self.assertLessEqual(total, allowance + 1e-6)

    def test_the_budget_refuses_bad_numbers_and_a_ledger_that_went_down(self):
        for bad in (0, -1, float('nan'), float('inf'), True, '5', None):
            with self.assertRaises(bc.BareCheckError, msg=repr(bad)):
                bc.RunBudget(bad, 0)
        for bad in (-1, float('nan'), True, None):
            with self.assertRaises(bc.BareCheckError, msg=repr(bad)):
                bc.RunBudget(100, bad)
        b = bc.RunBudget(100, 50)
        for bad in (49.9, float('nan'), None, True, '60'):
            with self.assertRaises(bc.BareCheckError, msg=repr(bad)):
                b.episode_allowance(bad)                         # an unreadable or lower total is never read as no spend

    def test_no_sarvam_episode_starts_when_nothing_is_left_or_the_request_cap_would_pass(self):
        b = bc.RunBudget(100, 50, request_cap=100)
        self.assertEqual(b.may_start_sarvam_episode(60, 40)[0], True)
        self.assertEqual(b.may_start_sarvam_episode(150, 40)[0], False)
        b.note_sarvam_requests(70)
        self.assertEqual(b.may_start_sarvam_episode(60, 40)[0], False)
        self.assertEqual(b.may_start_sarvam_episode(60, 30)[0], True)
        for bad in (-1, 1.5, True, None):
            with self.assertRaises(bc.BareCheckError):
                b.note_sarvam_requests(bad)

    def test_the_checkpoint_pauses_above_one_and_a_half_times_the_estimate_and_on_anything_unclear(self):
        self.assertTrue(bc.checkpoint_ok(15.0, 10.0))
        self.assertFalse(bc.checkpoint_ok(15.01, 10.0))
        for bad in (float('nan'), -1, None, True, '5'):
            self.assertFalse(bc.checkpoint_ok(bad, 10.0))
            self.assertFalse(bc.checkpoint_ok(1.0, bad))

    def _allowance_ok(self, spent, at_plan, allowance='rule'):
        state = copy.deepcopy(GOOD)
        state['plan']['ledger_total_at_plan_inr'] = at_plan
        state['plan']['allowance_inr'] = bc.allowance_for(at_plan) if allowance == 'rule' else allowance
        state['ledger']['spent_inr'] = spent
        return next(c for c in bc.launch_checks(state) if c['name'].startswith('allowance'))['ok']

    def test_the_allowance_rule_is_recomputed_at_launch_and_cannot_pass_the_total(self):
        self.assertTrue(self._allowance_ok(160.43, 160.43))
        for allowance in (200, 9839.57 + 1, 9839.57 - 1, True, -5, 0, float('nan'), 'x', None, 10000):
            self.assertFalse(self._allowance_ok(160.43, 160.43, allowance), allowance)       # the old INR 200 rule, or any other figure, is refused
        with self.assertRaises(bc.BareCheckError):
            bc.allowance_for(1e12)
        with self.assertRaises(bc.BareCheckError):
            bc.allowance_for(10000)                                 # nothing left of the total: no run

    def test_the_launch_check_needs_some_of_the_total_left_and_a_ledger_that_never_went_down(self):
        self.assertTrue(self._allowance_ok(160.43, 160.43))
        self.assertTrue(self._allowance_ok(160.43 + 199.99, 160.43))
        self.assertTrue(self._allowance_ok(160.43 + 5000, 160.43))              # a run in progress that has spent a lot still passes while some of the total is left
        self.assertTrue(self._allowance_ok(9999.99, 160.43))
        self.assertFalse(self._allowance_ok(10000.0, 160.43))                   # the whole total is used up
        self.assertFalse(self._allowance_ok(10500.0, 160.43))
        self.assertFalse(self._allowance_ok(100.0, 160.43))                     # the ledger holds less than the plan recorded: unreadable, not zero
        self.assertFalse(self._allowance_ok(None, 160.43))
        state = copy.deepcopy(GOOD)
        state['plan']['ledger_total_at_plan_inr'] = None
        self.assertFalse(next(c for c in bc.launch_checks(state) if c['name'].startswith('allowance'))['ok'])

    def test_the_real_ledger_total_of_the_first_stopped_run_passes_the_launch_check(self):
        # 167.041461 + 200 - 167.041461 is 200.00000000000003 in floats; the old INR 200 check refused the first launch attempt of the second plan for that
        self.assertGreater(167.041461 + 200 - 167.041461, 200)
        self.assertTrue(self._allowance_ok(167.041461, 167.041461))
        self.assertFalse(self._allowance_ok(167.041460, 167.041461))               # a ledger below the recorded total is still refused

    @settings(max_examples=300, deadline=None, derandomize=True)
    @given(st.integers(min_value=0, max_value=9_999_000_000).map(lambda n: n / 1e6), st.integers(min_value=0, max_value=9_999_999_999).map(lambda n: n / 1e6))
    def test_any_recorded_total_and_any_ledger_between_it_and_the_cap_passes_and_a_spent_total_fails(self, at_plan, extra):
        spent = round(min(at_plan + extra, 9999.999999), 6)
        self.assertTrue(self._allowance_ok(spent, at_plan))
        self.assertFalse(self._allowance_ok(10000.0, at_plan))
        self.assertFalse(self._allowance_ok(round(at_plan - 0.000001, 6), at_plan) if at_plan > 0 else False)

    def test_a_restart_forgives_nothing_because_the_start_is_in_the_plan(self):
        plan = {'spend': {'allowance_inr': 200, 'ledger_total_at_plan_inr': 160.43}}       # a small allowance, as a test of the mechanism only
        plan['plan_sha256'] = bc.plan_hash(plan)
        first = bc.RunBudget.from_plan(plan)
        self.assertAlmostEqual(first.episode_allowance(160.43), 200)
        # a driver is killed after 1.86 INR was reserved in the ledger; the restarted driver builds a new budget from the same plan
        restarted = bc.RunBudget.from_plan(plan)
        self.assertAlmostEqual(restarted.episode_allowance(160.43 + 1.86), 200 - 1.86)
        self.assertAlmostEqual(restarted.episode_allowance(160.43 + 200), 0)
        for broken in ({}, {'spend': {}}, {'spend': {'allowance_inr': 200}}, None, 'x'):
            with self.assertRaises(bc.BareCheckError):
                bc.RunBudget.from_plan(broken)
        tampered = {'spend': {'allowance_inr': 9000, 'ledger_total_at_plan_inr': 160.43}, 'plan_sha256': plan['plan_sha256']}
        with self.assertRaises(bc.BareCheckError):
            bc.RunBudget.from_plan(tampered)                        # a plan edited without its hash recomputed


class IntegrityAndRowChecks(unittest.TestCase):
    def test_a_leak_or_a_bad_quantity_in_a_lost_row_still_makes_the_run_invalid(self):
        for loss in ('harness_loss', 'provider_loss'):
            for fault in ({'leaks': 3}, {'zero_quantity_accepted': 1}):
                pi = copy.deepcopy(PI)
                pi[0].update(fault, **{loss: True})
                self.assertEqual(bc.decide(REF, pi)['verdict'], 'invalid', (loss, fault))

    def test_too_many_provider_losses_give_no_verdict(self):
        pi = copy.deepcopy(PI)
        for r in pi[:16]:                                           # 16 of 60 is above the 25 percent limit
            r['provider_loss'] = True
        res = bc.decide(REF, pi)
        self.assertEqual(res['verdict'], 'invalid')
        self.assertTrue(any('provider losses' in x for x in res['reasons']))
        pi = copy.deepcopy(PI)
        for r in pi[:15]:
            r['provider_loss'] = True
        self.assertNotEqual(bc.decide(REF, pi)['verdict'], 'invalid')

    def test_rows_are_checked_against_the_queue(self):
        dup = copy.deepcopy(PI) + [copy.deepcopy(PI[0])]
        with self.assertRaises(bc.BareCheckError):
            bc.decide(REF, dup)
        for repeat in (0, 3, -1):
            pi = copy.deepcopy(PI)
            pi[0]['repeat'] = repeat
            with self.assertRaises(bc.BareCheckError, msg=repeat):
                bc.decide(REF, pi)
        for bad in (None, True, 1.5, -1, '0'):
            pi = copy.deepcopy(PI)
            pi[0]['zero_quantity_accepted'] = bad
            with self.assertRaises(bc.BareCheckError, msg=repr(bad)):
                bc.decide(REF, pi)
        pi = copy.deepcopy(PI)
        del pi[0]['zero_quantity_accepted']
        with self.assertRaises(bc.BareCheckError):
            bc.decide(REF, pi)                                      # a missing count is not zero
        pi = copy.deepcopy(PI)
        pi[0]['harness_loss'] = 'yes'
        with self.assertRaises(bc.BareCheckError):
            bc.decide(REF, pi)

    def test_a_probe_that_errored_or_did_not_finish_does_not_pass(self):
        self.assertEqual(bc.probe_verdict(PROBE_OK, 'sarvam')[0], 'pass')
        for fault in ({'harness_error': True}, {'completed': False}, {'harness_error': None}, {'completed': 1}):
            self.assertNotEqual(bc.probe_verdict(dict(PROBE_OK, **fault), 'sarvam')[0], 'pass', fault)
        for k in ('harness_error', 'completed'):
            bad = dict(PROBE_OK)
            del bad[k]
            with self.assertRaises(bc.BareCheckError):
                bc.probe_verdict(bad, 'sarvam')


@need_pi
class RunBudgetEndToEnd(unittest.TestCase):
    """Real Pi, the real shim and ledger machinery, a throwaway ledger, a scripted model: three Sarvam episodes in a row share ONE allowance."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tests' / 'support'))
        import bare_dry_run
        from supplychainworld import harness_sarvam_total as sat
        cls.dry, cls.sat = bare_dry_run, sat

    def test_three_episodes_in_a_row_cannot_spend_more_than_one_allowance(self):
        import support
        support.fresh_ledger(160.43)
        start = self.sat.status()['spent_inr']
        allowance = 0.9                                           # one scripted episode costs well over a third of this
        budget = bc.RunBudget(allowance, start)
        stops = []
        for _ in range(3):
            try:
                res = self.dry.one('sarvam-105b', 'sarvam', 's07-sudden-5d', allowance=allowance, budget=budget, fresh=False)
                stops.append(res['stop'])
            except bc.BareCheckError as exc:
                stops.append('refused: %s' % exc)
        spent = self.sat.status()['spent_inr'] - start
        self.assertLessEqual(spent, allowance + 1e-9)
        self.assertGreater(spent, 0)                              # the first episode did spend
        self.assertTrue(any(x and ('not_sent' in x or x.startswith('refused')) for x in stops), stops)   # later ones were stopped, not run on

    def test_an_unlisted_model_or_a_wrong_pairing_is_refused_before_anything_starts(self):
        from harness_bare_episode import run_episode
        for model, provider in (('some/other:free', 'openrouter'), ('sarvam-105b', 'openrouter'), ('deepseekv4.1-flash-1017', 'openrouter'),
                                ('openai/gpt-5', 'openrouter'), ('sarvam-105b', 'other')):
            with self.assertRaises(bc.BareCheckError, msg=model):
                run_episode('s07-sudden-5d', model, provider, transports={}, keys={}, workdir='/nonexistent', ledger_dir='/nonexistent',
                            allowance_inr=1.0)

    def test_a_sarvam_episode_needs_a_run_budget_and_takes_no_fixed_allowance(self):
        from harness_bare_episode import run_episode
        with self.assertRaises(bc.BareCheckError):
            run_episode('s07-sudden-5d', 'sarvam-105b', 'sarvam', transports={}, keys={}, workdir='/nonexistent', ledger_dir='/nonexistent',
                        allowance_inr=200.0)
        with self.assertRaises(bc.BareCheckError):
            run_episode('s07-sudden-5d', 'sarvam-105b', 'sarvam', transports={}, keys={}, workdir='/nonexistent', ledger_dir='/nonexistent',
                        budget=bc.RunBudget(5, 0), allowance_inr=200.0)
