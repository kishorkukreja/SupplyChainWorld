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
    def test_probe_first_per_model_and_both_profiles_in_every_cell_counterbalanced(self):
        q = hb.build_queue(WORLD)
        for m in hb.MODELS:
            mine = [s for s in q if s['model'] == m['id']]
            self.assertEqual(mine[0]['kind'], 'probe')
            self.assertEqual((mine[0]['arm'], mine[0]['repeat'], mine[0]['fixture_id']), (hb.BASELINE, 0, WORLD['probe_fixture']))
            eps = [s for s in mine if s['kind'] == 'episode']
            self.assertEqual(len(eps), hb.REPEATS * len(WORLD['fixtures']) * 2)
            for a, b in zip(eps[0::2], eps[1::2]):
                want = hb.PROFILE_ORDER if a['repeat'] % 2 == 1 else tuple(reversed(hb.PROFILE_ORDER))      # counterbalanced by repeat
                self.assertEqual((a['arm'], b['arm']), want)
                self.assertEqual((a['fixture_id'], a['repeat']), (b['fixture_id'], b['repeat']))
            firsts = {e['arm'] for e in eps[0::2]}
            self.assertEqual(firsts, set(hb.PROFILE_ORDER))                           # each profile goes first in some cells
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
        others = [v['inr_episodes_est'] for m, v in e['per_model'].items() if m not in ('gemma4', 'sarvam-105b')]
        self.assertGreater(e['per_model']['gemma4']['inr_episodes_est'], 2 * max(others))     # Gemma is the largest unmeasured line
        self.assertGreater(e['per_model']['gemma4']['inr_episodes_est'], 2 * e['per_model']['sarvam-105b']['inr_episodes_est'])     # (sarvam-105b is counted at its ASSUMED double price)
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
                r['row'] = dict(r['row'], scored=False, completed=False, metrics=None, provider_loss=True)      # 5 of 60 cells of the profile lost to the provider
        res = hb.primary_result(rows)
        self.assertEqual(res['verdict'], 'full_better')                 # a quarter of one model's cells in one profile is under the limit of the whole profile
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

    def test_a_provider_loss_or_a_missing_partner_drops_the_cell_and_is_counted(self):
        rows = rows_from({MODEL_IDS[0]: [1.0, 2.0, 3.0]})
        rows.append(ep(MODEL_IDS[0], 'f4', 1, hb.BASELINE, 5.0))
        rows.append(ep(MODEL_IDS[0], 'f5', 1, hb.BASELINE, 5.0))
        lost = ep(MODEL_IDS[0], 'f5', 1, hb.CANDIDATE, None, scored=False, completed=False)
        lost['row']['provider_loss'] = True
        rows.append(lost)
        d = hb.dropped_pairs(rows)
        self.assertEqual((d['cells'], d['paired'], d['dropped']), (5, 3, 2))
        self.assertEqual(d['unscored_in_profile'], {hb.BASELINE: 0, hb.CANDIDATE: 2})
        self.assertEqual(d['counted_as_zero'], {hb.BASELINE: 0, hb.CANDIDATE: 0})

    def test_an_episode_that_ran_but_was_not_scored_counts_as_zero_orders_in_its_own_profile_for_both_profiles(self):
        m = MODEL_IDS[0]
        rows = [ep(m, 'f1', 1, hb.BASELINE, 1.0), ep(m, 'f1', 1, hb.CANDIDATE, None, scored=False, completed=False, stop='timed out after 1200s'),
                ep(m, 'f2', 1, hb.BASELINE, None, scored=False, completed=False, stop='timed out after 1200s'), ep(m, 'f2', 1, hb.CANDIDATE, 1.0)]
        diffs = hb.paired_differences(rows)[m]
        self.assertEqual(sorted(d for _, d in diffs), [-1.0, 1.0])              # a timeout costs its own profile one order, whichever profile it is
        self.assertEqual(hb.paired_differences(rows, itt=False), {})              # the complete-case view has no pair at all
        d = hb.dropped_pairs(rows)
        self.assertEqual(d['counted_as_zero'], {hb.BASELINE: 1, hb.CANDIDATE: 1})

    @SLOW
    @given(st.integers(0, 6))
    def test_losing_episodes_to_timeouts_never_helps_the_profile_that_lost_them(self, k):
        base = rows_from({m: [1.0] * 10 for m in MODEL_IDS})
        clean = hb.primary_result(base)['pooled_mean_diff']
        hurt = copy.deepcopy(base)
        n = 0
        for r in hurt:
            if r['arm'] == hb.CANDIDATE and r['model'] == MODEL_IDS[0] and n < k:
                r['row'] = dict(r['row'], scored=False, completed=False, metrics=None)
                r['stop'] = 'timed out after 1200s'
                n += 1
        self.assertLessEqual(hb.primary_result(hurt)['pooled_mean_diff'], clean + 1e-9)

    def test_duplicate_or_malformed_rows_make_the_result_inconclusive_and_are_counted(self):
        rows = rows_from({m: [3.0] * 10 for m in MODEL_IDS})
        self.assertEqual(hb.primary_result(rows)['verdict'], 'full_better')
        dup = rows + [copy.deepcopy(rows[0])]
        res = hb.primary_result(dup)
        self.assertEqual((res['verdict'], res['dropped']['duplicate_rows']), ('inconclusive', 1))
        bad = rows + [{'kind': 'episode', 'arm': hb.BASELINE, 'row': {}}, {'kind': 'episode', 'arm': hb.BASELINE, 'model': 'm', 'fixture_id': None, 'repeat': [1], 'row': {}}]
        res = hb.primary_result(bad)
        self.assertEqual((res['verdict'], res['dropped']['malformed_rows']), ('inconclusive', 2))
        for r in (dup, bad):
            hb.summarize(r)
            hb.should_extend(r, 1.0)

    def test_the_complete_case_estimate_is_shown_beside_the_primary_one(self):
        rows = rows_from({m: [3.0] * 10 for m in MODEL_IDS})
        res = hb.primary_result(rows)
        self.assertEqual(res['complete_case']['pooled_mean_diff'], res['pooled_mean_diff'])
        self.assertIn('rule', res)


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

    ragged = st.lists(st.fixed_dictionaries({'kind': st.just('episode')}, optional={
        'arm': st.one_of(st.sampled_from([hb.BASELINE, hb.CANDIDATE]), st.none(), st.integers()),
        'model': st.one_of(st.sampled_from(MODEL_IDS), st.none(), st.integers(), st.lists(st.integers(), max_size=2)),
        'fixture_id': st.one_of(st.sampled_from(['f1', 'f2']), st.none(), st.integers(), st.lists(st.integers(), max_size=2)),
        'repeat': st.one_of(st.integers(0, 6), st.none(), st.text(max_size=2), st.lists(st.integers(), max_size=2), st.booleans(), st.floats(allow_nan=True)),
        'row': st.one_of(st.none(), st.integers(), st.dictionaries(st.sampled_from(['scored', 'completed', 'metrics', 'provider_loss']), st.one_of(
            st.none(), st.booleans(), st.integers(), st.dictionaries(st.sampled_from(['otif_orders_met', 'net_cost']), st.one_of(st.none(), st.floats(allow_nan=True), st.text(max_size=3)), max_size=2)), max_size=3))}), max_size=25)

    @SLOW
    @given(ragged)
    def test_rows_missing_fields_or_of_the_wrong_type_never_crash_and_are_never_a_verdict_when_they_are_malformed(self, rows):
        s = hb.summarize(rows)
        json.dumps(s)
        self.assertIsInstance(hb.should_extend(rows, 1.0)['extend'], bool)
        if s['primary']['dropped']['malformed_rows'] or s['primary']['dropped']['duplicate_rows']:
            self.assertEqual(s['primary']['verdict'], 'inconclusive')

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

    NOISY = staticmethod(lambda: metrics_by(lambda s: (s['repeat'] + len(s['fixture_id'])) % 2 if s['arm'] == hb.CANDIDATE else int(s['repeat'] % 3 == 0)))

    def runner(self, fake, plan, repo=None, **kw):
        repo = repo or self.repo
        return hb.BenchmarkRun(plan, repo=repo, remote=run.Remote(repo), episode_fn=fake, reference_rows=[], ledger_path=Path(repo) / LEDGER_REL,
                               row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=fake.spent,
                               gate_fn=kw.pop('gate_fn', OK_GATE), **kw)

    def stop_for_extension(self, plan):
        fake = FakeEpisodes(self.repo, inr=0.1, metrics=self.NOISY())
        with self.assertRaises(run.RunStopped) as cm:
            self.runner(fake, plan).run()
        return fake, cm.exception

    def test_the_extension_pauses_for_the_owners_yes_and_runs_nothing_of_repeats_4_and_5(self):
        plan = small_plan(delta=0.01)                                           # a tiny delta: the rule is certain to fire
        fake, exc = self.stop_for_extension(plan)
        self.assertEqual(exc.reason, 'checkpoint')
        self.assertEqual(len(fake.calls), len(plan['queue']))
        self.assertTrue(all(c['repeat'] <= 3 for c in fake.calls))
        claim, state = self.origin_state()
        self.assertEqual(claim['status'], 'paused_checkpoint')                  # a RESUMABLE status, not 'stopped'
        self.assertEqual(state['extension_outcome'], 'waiting for the owner')
        self.assertTrue(state['extension_decision']['extend'])

    def test_the_owners_yes_on_a_resume_runs_the_extension_once_for_every_model_and_both_profiles(self):
        plan = small_plan(delta=0.01)
        fake, _ = self.stop_for_extension(plan)
        rid = self.origin_state()[0]['run_id']
        again = FakeEpisodes(self.repo, inr=0.1, metrics=self.NOISY())
        again.ledger.write_text(fake.ledger.read_text())
        self.runner(again, plan, resume_run_id=rid, ack_checkpoint=True, ack_takeover=True, extension_approved=True).run()
        ext = [c for c in fake.calls + again.calls if c['repeat'] > 3]
        self.assertEqual({c['repeat'] for c in ext}, {4, 5})
        self.assertEqual(len(ext), len(TWO_MODELS) * 2 * len(SMALL_WORLD['fixtures']) * 2)
        keys = [(c['model'], c['fixture_id'], c['repeat'], c['kind'], c['arm']) for c in fake.calls + again.calls]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(keys), len(plan['queue']) + len(plan['extension']['queue']))
        claim, state = self.origin_state()
        self.assertEqual((claim['status'], state['extension_outcome']), ('finished', 'approved by the owner'))

    def test_the_owner_can_decline_and_the_run_finishes_on_three_repeats_with_a_result(self):
        plan = small_plan(delta=0.01)
        fake, _ = self.stop_for_extension(plan)
        rid = self.origin_state()[0]['run_id']
        again = FakeEpisodes(self.repo, inr=0.1, metrics=self.NOISY())
        again.ledger.write_text(fake.ledger.read_text())
        self.runner(again, plan, resume_run_id=rid, ack_checkpoint=True, ack_takeover=True, extension_declined=True).run()
        self.assertEqual(again.calls, [])
        claim, state = self.origin_state()
        self.assertEqual((claim['status'], state['extension_outcome']), ('finished', 'declined by the owner'))
        out = json.loads(self.env.origin_file('%s/%s/result.json' % (run.RUNS_REL, claim['run_id'])))
        self.assertEqual(out['extension_outcome'], 'declined by the owner')

    def test_a_resume_without_a_decision_stops_again_and_approval_on_a_first_launch_is_refused(self):
        plan = small_plan(delta=0.01)
        fake, _ = self.stop_for_extension(plan)
        rid = self.origin_state()[0]['run_id']
        again = FakeEpisodes(self.repo, inr=0.1, metrics=self.NOISY())
        again.ledger.write_text(fake.ledger.read_text())
        with self.assertRaises(run.RunStopped) as cm:
            self.runner(again, plan, resume_run_id=rid, ack_checkpoint=True, ack_takeover=True).run()
        self.assertEqual((cm.exception.reason, again.calls), ('checkpoint', []))
        with self.assertRaises(run.RunStopped) as cm:
            hb.BenchmarkRun(small_plan(), repo=self.repo, remote=run.Remote(self.repo), episode_fn=again, reference_rows=[], ledger_path=Path(self.repo) / LEDGER_REL,
                            row_fn=lambda x, rep: x['row'], probe_facts_fn=lambda x: x['probe'], spent_fn=again.spent, gate_fn=OK_GATE, extension_approved=True).run()
        self.assertEqual(cm.exception.reason, 'extension_approval_needs_resume')
        with self.assertRaises(run.RunStopped):
            self.runner(again, plan, extension_approved=True, extension_declined=True)

    def test_a_crash_in_the_middle_of_the_extension_resumes_with_the_same_decision_and_the_same_total(self):
        plan = small_plan(delta=0.01)
        fake, _ = self.stop_for_extension(plan)
        rid = self.origin_state()[0]['run_id']
        n = {'k': 0}
        mid = FakeEpisodes(self.repo, inr=0.1, metrics=self.NOISY())
        mid.ledger.write_text(fake.ledger.read_text())
        orig = mid.__call__

        def crashy(step, budget, translation):
            n['k'] += 1
            if n['k'] == 5:
                raise RuntimeError('the container died')
            return orig(step, budget, translation)
        with self.assertRaises(RuntimeError):
            self._crash(mid, crashy, plan, rid)
        last = FakeEpisodes(self.env.clone(), inr=0.1, metrics=self.NOISY())
        last.ledger.write_text(mid.ledger.read_text())
        repo2 = last.ledger.parents[1]
        self.runner(last, plan, repo=repo2, resume_run_id=rid, ack_takeover=True, extension_approved=True).run()
        keys = [(c['model'], c['fixture_id'], c['repeat'], c['kind'], c['arm']) for c in fake.calls + mid.calls + last.calls]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(keys), len(plan['queue']) + len(plan['extension']['queue']))

    def _crash(self, mid, crashy, plan, rid):
        r = self.runner(mid, plan, resume_run_id=rid, ack_checkpoint=True, ack_takeover=True, extension_approved=True)
        r.episode_fn = crashy
        return r.run()

    def test_a_quiet_run_does_not_extend_even_with_the_approval(self):
        fake = FakeEpisodes(self.repo, inr=0.1, metrics=metrics_by(lambda s: 1))
        plan = small_plan(delta=0.2)
        self.go(fake, plan)
        self.assertEqual(len(fake.calls), len(plan['queue']))
        self.assertEqual(self.origin_state()[0]['status'], 'finished')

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

    def _cut_off_run(self, fake, plan, repo, rid=None, at=4, **kw):
        n = {'k': 0}
        orig = fake.__call__

        def cutting(step, budget, translation):
            n['k'] += 1
            if n['k'] == at:
                raise hb.MachineCutOff('the container died')
            return orig(step, budget, translation)
        r = hb.BenchmarkRun(plan, repo=repo, remote=run.Remote(repo), episode_fn=cutting, reference_rows=[], ledger_path=Path(repo) / LEDGER_REL,
                            row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=fake.spent, gate_fn=OK_GATE,
                            resume_run_id=rid, ack_takeover=rid is not None, **kw)
        return r.run()

    def test_an_episode_cut_off_by_our_machine_is_rerun_once_listed_and_never_scored_as_zero(self):
        plan = small_plan()
        fake = FakeEpisodes(self.repo, inr=0.2)
        with self.assertRaises(hb.MachineCutOff):
            self._cut_off_run(fake, plan, self.repo)
        claim, state = self.origin_state()
        self.assertEqual(claim['status'], 'active')                            # interrupted and resumable, not stopped, not finished
        self.assertEqual(sum(state['started'].values()), len(fake.calls) + 1)   # the cut-off step has a started record and no row
        rows = [json.loads(x) for x in self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, claim['run_id'])).splitlines()]
        self.assertEqual(len(rows), 3)
        fake2 = FakeEpisodes(self.env.clone(), inr=0.2)
        fake2.ledger.write_text(fake.ledger.read_text())
        repo2 = fake2.ledger.parents[1]
        hb.BenchmarkRun(plan, repo=repo2, remote=run.Remote(repo2), episode_fn=fake2, reference_rows=[], ledger_path=Path(repo2) / LEDGER_REL,
                        row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=fake2.spent, gate_fn=OK_GATE,
                        resume_run_id=claim['run_id'], ack_takeover=True).run()
        claim, state = self.origin_state()
        self.assertEqual(claim['status'], 'finished')
        self.assertEqual(len(state['reruns']), 1)
        out = json.loads(self.env.origin_file('%s/%s/result.json' % (run.RUNS_REL, claim['run_id'])))
        self.assertEqual(len(out['reruns']), 1)
        rows = [json.loads(x) for x in self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, claim['run_id'])).splitlines()]
        self.assertEqual(len(rows), len(plan['queue']))                         # every step exactly once
        self.assertEqual(sorted(r['attempt'] for r in rows).count(2), 1)       # and the rerun one says so

    def test_a_second_cut_off_of_the_same_episode_stops_the_run_for_the_owner(self):
        plan = small_plan()
        fake = FakeEpisodes(self.repo, inr=0.2)
        with self.assertRaises(hb.MachineCutOff):
            self._cut_off_run(fake, plan, self.repo)
        rid = self.origin_state()[0]['run_id']
        second = FakeEpisodes(self.env.clone(), inr=0.2)
        second.ledger.write_text(fake.ledger.read_text())
        repo2 = second.ledger.parents[1]
        with self.assertRaises(hb.MachineCutOff):
            self._cut_off_run(second, plan, repo2, rid=rid, at=1)               # the very step that was cut off before, cut off again
        third = FakeEpisodes(self.env.clone(), inr=0.2)
        third.ledger.write_text(second.ledger.read_text())
        repo3 = third.ledger.parents[1]
        kw = dict(plan=plan, repo=repo3, remote=run.Remote(repo3), episode_fn=third, reference_rows=[], ledger_path=Path(repo3) / LEDGER_REL,
                  row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=third.spent, gate_fn=OK_GATE,
                  resume_run_id=rid, ack_takeover=True, ack_checkpoint=True)
        with self.assertRaises(run.RunStopped) as cm:
            hb.BenchmarkRun(**kw).run()
        self.assertIn('cut_off_twice', str(cm.exception))
        self.assertEqual(third.calls, [])                                       # nothing more is spent, and nothing is scored as zero
        self.assertEqual(self.origin_state()[0]['status'], 'paused_checkpoint')  # RESUMABLE: the owner's decision, not a dead end
        # the owner's separate yes gives it exactly one more attempt
        fourth = FakeEpisodes(self.env.clone(), inr=0.2)
        fourth.ledger.write_text(third.ledger.read_text())
        repo4 = fourth.ledger.parents[1]
        kw.update(repo=repo4, remote=run.Remote(repo4), episode_fn=fourth, ledger_path=Path(repo4) / LEDGER_REL, spent_fn=fourth.spent)
        hb.BenchmarkRun(allow_third_attempt=True, **kw).run()
        claim, state = self.origin_state()
        self.assertEqual(claim['status'], 'finished')
        self.assertEqual([r['attempt'] for r in state['reruns']], [2, 3])

    def test_the_started_counts_and_cut_off_requests_survive_a_resume_and_a_malformed_record_is_refused(self):
        plan = small_plan()
        fake = FakeEpisodes(self.repo, inr=0.2)
        with self.assertRaises(hb.MachineCutOff):
            self._cut_off_run(fake, plan, self.repo)
        claim, state = self.origin_state()
        again = FakeEpisodes(self.env.clone(), inr=0.2)
        again.ledger.write_text(fake.ledger.read_text())
        repo2 = again.ledger.parents[1]
        r = hb.BenchmarkRun(plan, repo=repo2, remote=run.Remote(repo2), episode_fn=again, reference_rows=[], ledger_path=Path(repo2) / LEDGER_REL,
                            row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=again.spent, gate_fn=OK_GATE,
                            resume_run_id=claim['run_id'], ack_takeover=True)
        r.start()
        self.assertEqual(r.state['started'], state['started'])               # present from the very first push of the resumed run
        pushed = json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, claim['run_id'])))
        self.assertEqual(pushed['started'], state['started'])

    def test_a_run_that_crosses_the_price_cutoff_pauses_resumable_and_goes_on_once_the_read_is_recorded(self):
        plan = small_plan()
        fake = FakeEpisodes(self.repo, inr=0.2)
        asked = {'n': 0}

        def price():
            asked['n'] += 1
            return (asked['n'] <= 3), 'the page showed no 2027 price'
        with self.assertRaises(run.RunStopped) as cm:
            self.runner(fake, plan, price_check=price).run()
        self.assertEqual(cm.exception.reason, 'checkpoint')
        self.assertIn('introductory_prices', str(cm.exception))
        self.assertEqual(len(fake.calls), 3)                                    # nothing was started after the check failed
        claim, state = self.origin_state()
        self.assertEqual(claim['status'], 'paused_checkpoint')
        again = FakeEpisodes(self.env.clone(), inr=0.2)
        again.ledger.write_text(fake.ledger.read_text())
        repo2 = again.ledger.parents[1]
        self.runner(again, plan, repo=repo2, resume_run_id=claim['run_id'], ack_checkpoint=True, ack_takeover=True, price_check=lambda: (True, 'read')).run()
        self.assertEqual(self.origin_state()[0]['status'], 'finished')
        self.assertEqual(len(fake.calls) + len(again.calls), len(plan['queue']))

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

class StrictEpisodes(FakeEpisodes):
    """Reads the arm the way the real episode function does (hb.step_arm), and answers a probe by a script: `retry_ok` models need the translated retry and then
    pass; `never` models fail both ways. Every other model passes at once."""

    def __init__(self, repo, retry_ok=(), never=(), **kw):
        super().__init__(repo, **kw)
        self.retry_ok, self.never = set(retry_ok), set(never)
        self.arms = []

    def __call__(self, step, budget, translation):
        self.arms.append(hb.step_arm(step))
        out = super().__call__(step, budget, translation)
        if step['kind'] == 'probe' and (step['model'] in self.never or (step['model'] in self.retry_ok and translation is None)):
            out['probe'] = dict(out['probe'], accepted_actions=0, translated=0)
        return out


class TheMissingArm(unittest.TestCase):
    """The live run acad5deffe59 stopped at Qwen4's probe: the base driver builds the translated retry of a probe WITHOUT an 'arm', and the episode function
    read step['arm']. A probe is always plain Pi."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = Env(self.tmp.name)
        self.repo = self.env.clone()

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, fake, plan=None):
        plan = plan or small_plan()
        return hb.BenchmarkRun(plan, repo=self.repo, remote=run.Remote(self.repo), episode_fn=fake, reference_rows=[], ledger_path=Path(self.repo) / LEDGER_REL,
                               row_fn=lambda x, rep: dict(x['row'], repeat=rep), probe_facts_fn=lambda x: x['probe'], spent_fn=fake.spent, gate_fn=OK_GATE).run()

    def test_the_real_episode_function_takes_the_translated_retry_step_without_an_arm(self):
        import harness_benchmark_episode as bee
        seen = []
        orig = bee.run_profile_episode
        bee.run_profile_episode = lambda arm, fixture, model, provider, **kw: seen.append((arm, fixture, model, provider, kw.get('translation'))) or {'stop': None}
        try:
            fn = bee.build_episode_fn({}, {}, self.tmp.name, world='v0.9')
            retry = {'kind': 'probe', 'model': 'qwen/qwen4-35b-a3b', 'provider': 'nvidia', 'fixture_id': 's09-sudden-5d', 'repeat': 0}      # exactly what harness_bare_run builds
            fn(retry, None, 'json_in_text')
        finally:
            bee.run_profile_episode = orig
        self.assertEqual(seen[0][0], hb.BASELINE)
        self.assertEqual(seen[0][4], 'json_in_text')

    def test_the_driver_builds_a_retry_step_without_an_arm_and_the_run_carries_on(self):
        nemo = 'nvidia/nemotron-3-ultra-550b-a55b:free'
        fake = StrictEpisodes(self.repo, retry_ok=[nemo])
        self.go(fake)
        retry = [c for c in fake.calls if c['kind'] == 'probe' and c['model'] == nemo]
        self.assertEqual(len(retry), 2)
        self.assertNotIn('arm', retry[1])               # the shape that crashed the live run
        claim = json.loads(self.env.origin_file(run.CLAIM_REL))
        self.assertEqual(claim['status'], 'finished')
        self.assertEqual(set(fake.arms), {hb.BASELINE, hb.CANDIDATE})

    def test_a_probe_that_fails_both_ways_sets_the_model_aside_and_the_run_still_finishes(self):
        nemo = 'nvidia/nemotron-3-ultra-550b-a55b:free'
        fake = StrictEpisodes(self.repo, never=[nemo])
        self.go(fake)
        claim = json.loads(self.env.origin_file(run.CLAIM_REL))
        state = json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, claim['run_id'])))
        self.assertEqual(claim['status'], 'finished')
        self.assertIn(nemo, json.dumps(state['excluded']))
        self.assertFalse([c for c in fake.calls if c['kind'] == 'episode' and c['model'] == nemo])

    @SLOW
    @given(st.dictionaries(st.sampled_from(['kind', 'arm', 'model', 'provider', 'fixture_id', 'repeat']),
                           st.one_of(st.none(), st.integers(), st.text(max_size=8), st.sampled_from(['probe', 'episode', hb.BASELINE, hb.CANDIDATE, 'bare', 'full_v1'])),
                           max_size=6))
    def test_step_arm_returns_a_known_profile_or_refuses_cleanly_never_a_keyerror(self, step):
        try:
            arm = hb.step_arm(step)
        except ValueError:
            return
        self.assertIn(arm, hb.PROFILE_ORDER)

    def test_every_queued_step_and_the_extension_steps_have_an_arm(self):
        plan = hb.build_plan(world=SMALL_WORLD, delta_otif=0.2, ledger_total_at_plan_inr=BASE, rule_files_sha256={'x': 'b' * 64}, price_table_sha256='d' * 64,
                             bench_files_sha256={'y': 'a' * 64}, configs={q: 'c' * 64 for q in hb.PROFILE_ORDER}, models=TWO_MODELS)
        for step in list(plan['queue']) + list(plan['extension']['queue']):
            self.assertIn(hb.step_arm(step), hb.PROFILE_ORDER)
        self.assertEqual(hb.step_arm({'kind': 'probe'}), hb.BASELINE)
        for bad in ({'kind': 'episode'}, {'kind': 'episode', 'arm': None}, {'kind': 'probe', 'arm': 'bare'}):
            with self.assertRaises(ValueError):
                hb.step_arm(bad)

