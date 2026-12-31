"""Issue #150: the final S01 benchmark's rules: the paired queue, the plan, the pooled analysis and the one-time extension rule. No model call, no network.

Properties: swapping the two profiles flips the pooled estimate and the verdict; the extension rule never reads an effect or a sign (adding a constant
to one profile's metric inside a model, or negating every difference, leaves it unchanged); the same rows always give the same interval; no junk rows can
crash the summary. Pinned: the time limit is one number for every step, a plan cannot be built without the owner's delta.
"""
import copy
import json
import math
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_benchmark as hb

SLOW = settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck), derandomize=True)
WORLD = {'name': 'test-world', 'fixtures': ['f1', 'f2', 'f3', 'f4', 'f5'], 'probe_fixture': 'f1',
         'horizon_days': {'f1': 5, 'f2': 10, 'f3': 10, 'f4': 10, 'f5': 10}}
MODEL_IDS = [m['id'] for m in hb.MODELS]


def ep(model, fixture, repeat, arm, otif, scored=True, completed=True, stop=None):
    return {'kind': 'episode', 'model': model, 'fixture_id': fixture, 'repeat': repeat, 'arm': arm, 'requests': 10, 'inr': 0.0, 'stop': stop,
            'row': {'completed': completed, 'scored': scored, 'invalid_actions': 0,
                    'metrics': {'otif_orders_met': otif, 'net_cost': 1.0, 'unit_days_late': 0.0} if scored else None}}


def rows_from(diffs_by_model, base=10.0):
    """Rows whose paired differences (full minus bare) are exactly the given numbers: one cell per number."""
    rows = []
    for model, ds in diffs_by_model.items():
        for i, d in enumerate(ds):
            f, rep = WORLD['fixtures'][i % 5], 1 + i // 5
            rows.append(ep(model, f, rep, hb.BASELINE, base))
            rows.append(ep(model, f, rep, hb.CANDIDATE, base + d))
    return rows


diff_lists = st.dictionaries(st.sampled_from(MODEL_IDS), st.lists(st.integers(-8, 8).map(float), min_size=1, max_size=15), min_size=1, max_size=6)


class TheQueue(unittest.TestCase):
    def test_probe_first_per_model_and_both_profiles_in_every_cell_bare_first(self):
        q = hb.build_queue(WORLD)
        for m in hb.MODELS:
            mine = [s for s in q if s['model'] == m['id']]
            self.assertEqual(mine[0]['kind'], 'probe')
            self.assertEqual((mine[0]['arm'], mine[0]['repeat'], mine[0]['fixture_id']), (hb.BASELINE, 0, WORLD['probe_fixture']))
            eps = [s for s in mine if s['kind'] == 'episode']
            self.assertEqual(len(eps), hb.REPEATS * len(WORLD['fixtures']) * 2)
            for a, b in zip(eps[0::2], eps[1::2]):
                self.assertEqual((a['arm'], b['arm']), hb.PROFILE_ORDER)
                self.assertEqual((a['fixture_id'], a['repeat']), (b['fixture_id'], b['repeat']))
        self.assertEqual([m['id'] for m in hb.MODELS][:2], ['nvidia/nemotron-3-ultra-550b-a55b:free', 'qwen/qwen4-35b-a3b'])   # free first, Sarvam after

    def test_the_extension_is_repeats_4_and_5_only_and_never_overlaps(self):
        q = hb.build_queue(WORLD)
        ext = hb.build_queue(WORLD, repeats=hb.EXTENDED_REPEATS, first_repeat=hb.REPEATS + 1, probe=False)
        self.assertEqual({s['repeat'] for s in ext}, {4, 5})
        self.assertFalse({tuple(sorted(s.items())) for s in q} & {tuple(sorted(s.items())) for s in ext})
        self.assertEqual(len(ext), len(hb.MODELS) * 2 * len(WORLD['fixtures']) * 2)

    def test_every_model_is_runnable_on_its_own_route_only(self):
        runnable = {(m['id'], m['provider']) for m in bc.RUNNABLE_MODELS}
        for m in hb.MODELS:
            self.assertIn((m['id'], m['provider']), runnable)

    def test_a_bad_world_is_refused(self):
        for bad in ({}, dict(WORLD, probe_fixture='nope'), dict(WORLD, fixtures=['a', 'a'], probe_fixture='a'), dict(WORLD, horizon_days={'f1': 0})):
            with self.assertRaises(hb.BenchmarkError):
                hb.build_queue(bad)


class ThePlan(unittest.TestCase):
    def make(self, **over):
        kw = dict(world=WORLD, delta_otif=1.0, ledger_total_at_plan_inr=321.0, rule_files_sha256={'x': 'b' * 64}, price_table_sha256='d' * 64,
                  bench_files_sha256={'y': 'a' * 64}, configs={p: 'c' * 64 for p in hb.PROFILE_ORDER})
        kw.update(over)
        return hb.build_plan(**kw)

    def test_no_delta_no_plan(self):
        for bad in (None, 0, -1, float('nan'), float('inf'), True, '1'):
            with self.assertRaises(hb.BenchmarkError):
                self.make(delta_otif=bad)

    def test_one_time_limit_for_every_step_and_the_hash_covers_it(self):
        p = self.make()
        self.assertEqual(p['episode_timeout_s'], 1200)
        self.assertGreater(p['episode_timeout_s'], 300)
        self.assertEqual(p['plan_sha256'], bc.plan_hash(p))
        q = copy.deepcopy(p)
        q['episode_timeout_s'] = 300
        self.assertNotEqual(bc.plan_hash(q), p['plan_sha256'])
        self.assertTrue(all('timeout' not in s for s in p['queue']))          # no step carries its own limit

    def test_the_estimate_adds_the_advisor_for_every_model_and_gemma_dominates(self):
        e = self.make()['estimate']
        self.assertTrue(all(v['inr_advisor_est'] > 0 for v in e['per_model'].values()))
        self.assertEqual(e['per_model']['nvidia/nemotron-3-ultra-550b-a55b:free']['inr_episodes_est'], 0.0)
        self.assertGreater(e['per_model']['gemma4']['inr_episodes_est'], 3 * e['per_model']['sarvam-105b']['inr_episodes_est'])
        self.assertTrue(1000 < e['expected_sarvam_inr'] < 1700, e['expected_sarvam_inr'])
        self.assertLess(e['range_sarvam_inr'][0], e['expected_sarvam_inr'])
        self.assertGreater(e['range_sarvam_inr'][1], e['expected_sarvam_inr'])

    def test_request_caps_and_the_owner_set_delta_are_in_the_plan(self):
        p = self.make(delta_otif=2.5)
        self.assertEqual(p['extension']['delta_otif'], 2.5)
        for f in WORLD['fixtures']:
            self.assertEqual(p['per_episode_request_cap'][hb.BASELINE][f], bc.REQUESTS_PER_DAY * WORLD['horizon_days'][f])
            self.assertGreater(p['per_episode_request_cap'][hb.CANDIDATE][f], p['per_episode_request_cap'][hb.BASELINE][f])


class ThePooledAnalysis(unittest.TestCase):
    def test_a_clear_gain_is_shown_a_clear_loss_too_and_noise_is_not(self):
        gain = {m: [2.0, 3.0, 2.0, 4.0, 3.0, 2.0, 3.0, 3.0, 2.0, 3.0] for m in MODEL_IDS}
        self.assertEqual(hb.primary_result(rows_from(gain))['verdict'], 'full_better')
        loss = {m: [-d for d in v] for m, v in gain.items()}
        self.assertEqual(hb.primary_result(rows_from(loss))['verdict'], 'bare_better')
        noise = {m: [3.0, -3.0, 2.0, -2.0, 1.0, -1.0, 4.0, -4.0, 0.0, 0.0] for m in MODEL_IDS}
        self.assertEqual(hb.primary_result(rows_from(noise))['verdict'], 'not_shown')

    def test_too_few_models_or_too_many_unscored_cells_is_inconclusive_not_a_verdict(self):
        gain = {m: [3.0] * 10 for m in MODEL_IDS[:3]}
        self.assertEqual(hb.primary_result(rows_from(gain))['verdict'], 'inconclusive')
        full = {m: [3.0] * 10 for m in MODEL_IDS}
        rows = rows_from(full)
        for r in rows:
            if r['arm'] == hb.CANDIDATE and r['model'] == MODEL_IDS[0] and r['repeat'] == 1:
                r['row'] = dict(r['row'], scored=False, completed=False, metrics=None)      # 5 of 10 cells of one model in one profile: a quarter of... see below
        res = hb.primary_result(rows)
        self.assertIn(res['verdict'], ('full_better', 'inconclusive'))
        many = rows_from(full)
        for r in many:
            if r['arm'] == hb.CANDIDATE and r['model'] in MODEL_IDS[:3]:
                r['row'] = dict(r['row'], scored=False, completed=False, metrics=None)
        self.assertEqual(hb.primary_result(many)['verdict'], 'inconclusive')

    @SLOW
    @given(diff_lists)
    def test_swapping_the_profiles_flips_the_estimate_and_the_verdict(self, diffs):
        rows = rows_from(diffs)
        swapped = [dict(r, arm=(hb.CANDIDATE if r['arm'] == hb.BASELINE else hb.BASELINE)) for r in rows]
        a, b = hb.primary_result(rows), hb.primary_result(swapped)
        if a['pooled_mean_diff'] is not None:
            self.assertAlmostEqual(a['pooled_mean_diff'], -b['pooled_mean_diff'], places=5)
        flip = {'full_better': 'bare_better', 'bare_better': 'full_better', 'not_shown': 'not_shown', 'inconclusive': 'inconclusive'}
        self.assertEqual(flip[a['verdict']], b['verdict'])

    @SLOW
    @given(diff_lists)
    def test_the_pooled_estimate_is_the_mean_of_the_model_means(self, diffs):
        res = hb.primary_result(rows_from(diffs))
        means = [sum(v) / len(v) for v in diffs.values()]
        self.assertAlmostEqual(res['pooled_mean_diff'], sum(means) / len(means), places=5)

    @SLOW
    @given(diff_lists)
    def test_the_interval_is_deterministic_ordered_and_brackets_a_resample_of_the_data(self, diffs):
        rows = rows_from(diffs)
        a, b = hb.primary_result(rows), hb.primary_result(list(reversed(rows)))
        self.assertEqual(a['interval_95'], b['interval_95'])                         # same rows, any order, same interval
        lo, hi = a['interval_95']
        self.assertLessEqual(lo, hi)
        allv = [x for v in diffs.values() for x in v]
        self.assertGreaterEqual(lo, min(allv) - 1e-9)
        self.assertLessEqual(hi, max(allv) + 1e-9)

    def test_an_unscored_or_missing_partner_drops_the_pair_and_is_counted(self):
        rows = rows_from({MODEL_IDS[0]: [1.0, 2.0, 3.0]})
        rows.append(ep(MODEL_IDS[0], 'f4', 1, hb.BASELINE, 5.0))
        rows.append(ep(MODEL_IDS[0], 'f5', 1, hb.BASELINE, 5.0))
        rows.append(ep(MODEL_IDS[0], 'f5', 1, hb.CANDIDATE, None, scored=False, completed=False))
        d = hb.dropped_pairs(rows)
        self.assertEqual((d['cells'], d['paired'], d['dropped']), (5, 3, 2))
        self.assertEqual(d['unscored_in_profile'], {hb.BASELINE: 0, hb.CANDIDATE: 2})


class TheExtensionRule(unittest.TestCase):
    @SLOW
    @given(diff_lists, st.floats(0.05, 5.0))
    def test_it_never_reads_the_effect_or_the_sign(self, diffs, delta):
        base = hb.should_extend(rows_from(diffs), delta)
        neg = hb.should_extend(rows_from({m: [-d for d in v] for m, v in diffs.items()}), delta)
        shifted = hb.should_extend(rows_from({m: [d + 7.5 * (i + 1) for d in v] for i, (m, v) in enumerate(diffs.items())}), delta)
        for other in (neg, shifted):
            self.assertEqual(base['extend'], other['extend'])
            for k in ('s_within', 'se', 'detectable'):
                if base[k] is None:
                    self.assertIsNone(other[k])
                else:
                    self.assertAlmostEqual(base[k], other[k], places=6)

    def test_noisy_data_extends_quiet_data_does_not_and_the_second_extension_never_happens(self):
        noisy = {m: [6.0, -6.0, 5.0, -5.0, 4.0, -4.0, 6.0, -6.0, 5.0, -5.0, 4.0, -4.0, 3.0, -3.0, 0.0] for m in MODEL_IDS}
        quiet = {m: [1.0] * 15 for m in MODEL_IDS}
        self.assertTrue(hb.should_extend(rows_from(noisy), 1.0)['extend'])
        self.assertFalse(hb.should_extend(rows_from(quiet), 1.0)['extend'])
        self.assertFalse(hb.should_extend(rows_from(noisy), 1.0, repeats_done=5)['extend'])
        self.assertFalse(hb.should_extend(rows_from(noisy), 1000.0)['extend'])

    def test_too_few_pairs_means_no_extension_and_a_bad_delta_is_refused(self):
        self.assertFalse(hb.should_extend([], 1.0)['extend'])
        self.assertFalse(hb.should_extend(rows_from({MODEL_IDS[0]: [1.0]}), 1.0)['extend'])
        for bad in (0, -1, None, float('nan'), True):
            with self.assertRaises(hb.BenchmarkError):
                hb.should_extend([], bad)


class JunkRows(unittest.TestCase):
    junk = st.lists(st.one_of(st.none(), st.integers(), st.text(max_size=8), st.dictionaries(st.text(max_size=6), st.one_of(st.none(), st.integers(), st.text(max_size=6), st.floats(allow_nan=True)), max_size=6),
                              st.fixed_dictionaries({'kind': st.just('episode'), 'arm': st.sampled_from([hb.BASELINE, hb.CANDIDATE, 'x']), 'model': st.text(max_size=5),
                                                     'fixture_id': st.text(max_size=3), 'repeat': st.integers(0, 6),
                                                     'row': st.dictionaries(st.sampled_from(['scored', 'completed', 'metrics', 'invalid_actions']),
                                                                            st.one_of(st.none(), st.booleans(), st.integers(), st.dictionaries(st.text(max_size=8), st.one_of(st.none(), st.floats(allow_nan=True), st.text(max_size=4)), max_size=3)),
                                                                            max_size=4)})), max_size=30)

    @SLOW
    @given(junk)
    def test_summary_and_extension_never_crash_and_report_inconclusive_when_unsure(self, rows):
        s = hb.summarize(rows)
        self.assertIn(s['primary']['verdict'], ('full_better', 'bare_better', 'not_shown', 'inconclusive'))
        json.dumps(s)
        self.assertIsInstance(hb.should_extend(rows, 1.0)['extend'], bool)
        for k in ('pooled_mean_diff',):
            v = s['primary'][k]
            self.assertTrue(v is None or math.isfinite(v))


# ---- the driver, end to end on real git remotes with fake episodes (the pilot's pattern)
import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

from supplychainworld import harness_bare_run as run  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from test_harness_bare_run import BASE, Env, GOOD_PROBE, LEDGER_REL, OK_GATE  # noqa: E402
from test_harness_pilot import FakeEpisodes, fake_row  # noqa: E402

SMALL_WORLD = {'name': 'small', 'fixtures': ['f1', 'f2'], 'probe_fixture': 'f1', 'horizon_days': {'f1': 5, 'f2': 10}}
TWO_MODELS = [m for m in hb.MODELS if m['id'] in ('nvidia/nemotron-3-ultra-550b-a55b:free', 'glm5.3-flash')]


def small_plan(delta=0.2):
    p = hb.build_plan(world=SMALL_WORLD, delta_otif=delta, ledger_total_at_plan_inr=BASE, rule_files_sha256={'x': 'b' * 64}, price_table_sha256='d' * 64,
                      bench_files_sha256={'y': 'a' * 64}, configs={q: 'c' * 64 for q in hb.PROFILE_ORDER}, models=TWO_MODELS)
    return p


def metrics_by(fn):
    def f(step):
        return {'net_cost': 100.0, 'unit_days_late': 2, 'otif_orders_met': fn(step)}
    return f


class TheDriver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = Env(self.tmp.name)
        self.repo = self.env.clone()

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, fake, plan=None, **kw):
        plan = plan or small_plan()
        r = hb.BenchmarkRun(plan, repo=self.repo, remote=run.Remote(self.repo), episode_fn=fake, reference_rows=[], ledger_path=Path(self.repo) / LEDGER_REL,
                            row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=fake.spent,
                            gate_fn=kw.pop('gate_fn', OK_GATE), **kw)
        return r.run()

    def origin_state(self):
        claim = json.loads(self.env.origin_file(run.CLAIM_REL))
        return claim, json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, claim['run_id'])))

    def test_a_whole_run_pairs_both_profiles_pushes_and_writes_a_pooled_result(self):
        plan = small_plan()
        fake = FakeEpisodes(self.repo, inr=0.5, metrics=metrics_by(lambda s: 1 if s['arm'] == hb.CANDIDATE else 0))
        res = self.go(fake, plan)
        self.assertEqual(len(fake.calls), len(plan['queue']))
        self.assertEqual([c['arm'] for c in fake.calls], [s['arm'] for s in plan['queue']])
        claim, state = self.origin_state()
        self.assertEqual(claim['status'], 'finished')
        out = json.loads(self.env.origin_file('%s/%s/result.json' % (run.RUNS_REL, claim['run_id'])))
        self.assertEqual(out['kind'], 'pooled paired comparison')
        self.assertEqual(out['primary']['pooled_mean_diff'], 1.0)
        self.assertEqual(res['verdict'], out['primary']['verdict'])
        self.assertEqual(res['verdict'], 'inconclusive')                       # two models only: fewer than the minimum, never a verdict

    def test_the_extension_is_never_run_without_the_owners_own_yes(self):
        noisy = metrics_by(lambda s: (s['repeat'] + len(s['fixture_id'])) % 2 if s['arm'] == hb.CANDIDATE else int(s['repeat'] % 3 == 0))
        fake = FakeEpisodes(self.repo, inr=0.1, metrics=noisy)
        plan = small_plan(delta=0.01)                                           # a tiny delta: the rule is certain to fire
        with self.assertRaises(run.RunStopped) as cm:
            self.go(fake, plan)
        self.assertEqual(cm.exception.reason, 'extension_needs_go')
        n = len(fake.calls)
        self.assertEqual(n, len(plan['queue']))                                 # repeats 1 to 3 only; nothing of repeats 4 and 5
        self.assertTrue(all(c['repeat'] <= 3 for c in fake.calls))
        claim, state = self.origin_state()
        self.assertEqual(state['stop']['reason'], 'extension_needs_go')
        self.assertTrue(state['extension_decision']['extend'])

    def test_with_the_approval_the_extension_runs_once_for_every_model_and_both_profiles(self):
        noisy = metrics_by(lambda s: (s['repeat'] + len(s['fixture_id'])) % 2 if s['arm'] == hb.CANDIDATE else int(s['repeat'] % 3 == 0))
        fake = FakeEpisodes(self.repo, inr=0.1, metrics=noisy)
        plan = small_plan(delta=0.01)
        self.go(fake, plan, extension_approved=True)
        ext = [c for c in fake.calls if c['repeat'] > 3]
        self.assertEqual({c['repeat'] for c in ext}, {4, 5})
        self.assertEqual(len(ext), len(TWO_MODELS) * 2 * len(SMALL_WORLD['fixtures']) * 2)
        self.assertEqual(len(fake.calls), len(plan['queue']) + len(plan['extension']['queue']))
        self.assertEqual(self.origin_state()[0]['status'], 'finished')

    def test_a_quiet_run_does_not_extend_even_with_the_approval(self):
        fake = FakeEpisodes(self.repo, inr=0.1, metrics=metrics_by(lambda s: 1))
        plan = small_plan(delta=0.2)
        self.go(fake, plan, extension_approved=True)
        self.assertEqual(len(fake.calls), len(plan['queue']))

    def test_a_crash_in_the_middle_resumes_without_repeating_a_finished_step(self):
        plan = small_plan()
        fake = FakeEpisodes(self.repo, inr=0.2)
        n = {'k': 0}
        orig = fake.__call__

        def crashy(step, budget, translation):
            n['k'] += 1
            if n['k'] == 9:
                raise RuntimeError('the container died')
            return orig(step, budget, translation)
        r1 = hb.BenchmarkRun(plan, repo=self.repo, remote=run.Remote(self.repo), episode_fn=crashy, reference_rows=[], ledger_path=Path(self.repo) / LEDGER_REL,
                             row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=fake.spent, gate_fn=OK_GATE)
        with self.assertRaises(RuntimeError):
            r1.run()
        claim, state = self.origin_state()
        before = [json.loads(x) for x in self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, claim['run_id'])).splitlines()]
        self.assertEqual(len(before), 8)
        fake2 = FakeEpisodes(self.env.clone(), inr=0.2)
        fake2.ledger.write_text(fake.ledger.read_text())
        repo2 = fake2.ledger.parents[1]
        r2 = hb.BenchmarkRun(plan, repo=repo2, remote=run.Remote(repo2), episode_fn=fake2, reference_rows=[], ledger_path=Path(repo2) / LEDGER_REL,
                             row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=fake2.spent, gate_fn=OK_GATE,
                             resume_run_id=claim['run_id'], ack_takeover=True)
        r2.run()
        done_first = {(r['model'], r['fixture_id'], r['repeat'], r['kind'], r['arm']) for r in before}
        again = {(c['model'], c['fixture_id'], c['repeat'], c['kind'], c['arm']) for c in fake2.calls}
        self.assertFalse(done_first & again)
        self.assertEqual(len(done_first) + len(fake2.calls), len(plan['queue']))

    def test_a_benchmark_file_changing_mid_run_stops_before_the_next_episode(self):
        fake = FakeEpisodes(self.repo, inr=0.1)
        ok = iter([True, True, False])
        with self.assertRaises(run.RunStopped) as cm:
            self.go(fake, step_check=lambda: next(ok, False))
        self.assertEqual(cm.exception.reason, 'benchmark_files_changed')
        self.assertEqual(len(fake.calls), 2)

    def test_the_checkpoint_pauses_when_the_first_sarvam_model_costs_over_one_and_a_half_times_its_estimate(self):
        plan = small_plan()
        est = plan['estimate']['per_model']['glm5.3-flash']
        per = (est['inr_probe_est'] + est['inr_full_set_est']) * 2.0 / (2 * 2 * 3 + 1)
        fake = FakeEpisodes(self.repo, inr=per)
        with self.assertRaises(run.RunStopped) as cm:
            self.go(fake, plan)
        self.assertEqual(cm.exception.reason, 'checkpoint')

    def test_a_pilot_or_bare_plan_is_not_a_benchmark_plan(self):
        fake = FakeEpisodes(self.repo)
        for bad in (dict(small_plan(), schema='harness-pilot-plan-1'), dict(small_plan(), schema=None)):
            with self.assertRaises(run.RunStopped) as cm:
                self.go(fake, bad)
            self.assertEqual(cm.exception.reason, 'plan_schema')




if __name__ == '__main__':
    unittest.main()
