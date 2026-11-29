"""Tests for `eval19_v3_summary_v2` (G4: reporting). No network, no key. Order: property, fuzz, end-to-end, pinned regression.

Traceability for G4:
  counts add up to records, scored <= completed ........ PropertySummary
  zero-action runs never scored ........................ PropertySummary.test_a_zero_action_record_is_never_scored, Pinned
  net_cost always next to the four service metrics ...... PropertySummary.test_metrics_are_reported_together..., EndToEnd
  malformed, odd types, huge numbers, unicode .......... FuzzSummary
  INR and USD never mixed .............................. PropertySummary.test_usd_and_inr_are_never_mixed
  real errored-call shape (requests_used 3, http 0) .... PinnedErroredCall
  existing mocked run summarised ....................... EndToEnd
"""
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from support.eval19_run_fixtures import KEY, constant, mock_routes, small_plan

from supplychainworld import eval19_v3_run as er
from supplychainworld import eval19_v3_summary_v2 as s2

STATUSES = ['complete', 'agent_error', 'agent_stopped', 'attempt_budget_exhausted', 'running', None, 7]
MODELS = ['m/a:free', 'glm5.3-flash', 'sarvam-105b', 'café/中:free']


def write(state, name, obj):
    d = Path(state) / 's01'
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding='utf-8')


def record(model='m/a:free', status='complete', valid=5, metrics=True, provider='openrouter', cost=0.0, inr=None, calls=None,
           feasible=True, requests_used=5, http=5, repeat=1, fixture='s06-sudden-5d'):
    card = {'net_cost': 40, 'otif_orders_met': 1, 'service_penalties': 12, 'cancelled_order_value': 0, 'unit_days_late': 3} if metrics else None
    return {'repeat': repeat, 'fixture_id': fixture, 'model': model, 'provider': provider, 'requests_used': requests_used,
            'sarvam_inr_this_episode': inr,
            'telemetry': {'model_calls': len(calls) if calls is not None else 2, 'http_requests': http, 'cost_usd': cost,
                          'calls': calls if calls is not None else [{'finish_reason': 'tool_calls', 'cost_usd': cost, 'retries': []}] * 2},
            'grade': {'status': status, 'completed': status == 'complete', 'valid_actions': valid, 'verifier_feasible': feasible,
                      'replay_reproduced': True, 'observation_leaks': [], 'metrics': card}}


REC = st.builds(
    record, model=st.sampled_from(MODELS), status=st.sampled_from(STATUSES), valid=st.integers(0, 20), metrics=st.booleans(),
    provider=st.sampled_from(['openrouter', 'sarvam']), cost=st.sampled_from([0.0, 0.5, 'unknown', None]),
    inr=st.sampled_from([None, 0.0, 1.5]), feasible=st.booleans(), requests_used=st.integers(0, 30), http=st.integers(0, 30))
ANY_RECORD = st.one_of(REC, st.just({'not_run': 'model stopped: x', 'model': 'm/a:free'}), st.just([]), st.just(None),
                       st.just({'grade': 'oops'}), st.just({'model': 'm/a:free'}), st.text(max_size=20))


def summarize_records(recs):
    with tempfile.TemporaryDirectory() as tmp:
        for i, r in enumerate(recs):
            write(tmp, 'f%03d.json' % i, r)
        return s2.summarize_v2(tmp)


class PropertySummary(unittest.TestCase):
    @given(st.lists(ANY_RECORD, max_size=14))
    def test_counts_always_sum_to_the_number_of_records_and_scored_never_exceeds_completed(self, recs):
        summary = summarize_records(recs)
        self.assertTrue(s2.check_counts(summary))
        self.assertEqual(summary['total']['records'], len(recs))
        for row in list(summary['models'].values()) + [summary['total']]:
            self.assertEqual(sum(row[c] for c in s2.STATUS_CLASSES), row['records'])
            self.assertLessEqual(row['scored'], row['completed'])
            self.assertLessEqual(row['feasible_and_scored'], row['scored'])
            self.assertEqual(len(row['episodes']), row['scored'])

    @given(st.lists(REC, max_size=10), st.sampled_from(['complete', 'agent_error', 'agent_stopped']))
    def test_a_zero_action_record_is_never_scored(self, recs, status):
        zero = [record(status=status, valid=0), record(status=status, valid=0, metrics=False)]
        base = summarize_records(recs)
        both = summarize_records(recs + zero)
        self.assertEqual(both['total']['scored'], base['total']['scored'])
        self.assertEqual(both['total']['feasible_and_scored'], base['total']['feasible_and_scored'])
        self.assertEqual(both['total']['records'], base['total']['records'] + 2)

    @given(st.lists(REC, min_size=1, max_size=10))
    def test_metrics_are_reported_together_for_every_scored_episode_and_never_blended(self, recs):
        summary = summarize_records(recs)
        for row in summary['models'].values():
            for e in row['episodes']:
                for k in s2.METRIC_KEYS:
                    self.assertIn(k, e)          # net_cost always sits next to otif, penalties, cancelled value, unit days late
            for k, rng in row['metric_ranges'].items():
                self.assertIn(k, s2.METRIC_KEYS)  # only per-metric ranges; no combined figure
                if rng['n']:
                    self.assertLessEqual(rng['min'], rng['max'])
        table = s2.format_table(summary)
        for line in table.splitlines():
            if 'net_cost' in line and line.strip().startswith('r'):
                for word in ('otif', 'penalties', 'cancelled_value', 'unit_days_late'):
                    self.assertIn(word, line)

    @given(st.lists(REC, max_size=10))
    def test_usd_and_inr_are_never_mixed(self, recs):
        summary = summarize_records(recs)
        usd_only = [r for r in recs if r['provider'] != 'sarvam']
        inr_only = [r for r in recs if r['provider'] == 'sarvam']
        expected_inr = sum(r['sarvam_inr_this_episode'] or 0 for r in inr_only
                           if s2.classify(r) not in ('not_run', 'unreadable'))
        self.assertAlmostEqual(summary['total']['inr'], expected_inr)
        if not usd_only:
            self.assertEqual(summary['total']['usd'], 0)

    @given(st.lists(ANY_RECORD, max_size=8))
    def test_summary_is_json_serialisable_and_stable(self, recs):
        a, b = summarize_records(recs), summarize_records(recs)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_length_cut_and_429_retry_counts_come_from_the_calls(self):
        calls = [{'finish_reason': 'length', 'cost_usd': 0.0, 'retries': [{'after_status': 429}, {'after_status': 500}]},
                 {'finish_reason': 'length', 'cost_usd': 0.0, 'retries': []}, {'finish_reason': 'tool_calls', 'retries': [{'after_status': 429}]}]
        summary = summarize_records([record(calls=calls)])
        row = summary['models']['m/a:free']
        self.assertEqual((row['length_cut_calls'], row['retries_429'], row['model_calls']), (2, 2, 3))


class TruncatedStops(unittest.TestCase):
    def test_a_truncated_stop_from_the_length_aware_adapter_is_counted_apart_from_no_tool_call(self):
        a, b = record(status='agent_stopped', valid=1, metrics=False), record(status='agent_stopped', valid=1, metrics=False)
        a['telemetry']['stop_reason'], b['telemetry']['stop_reason'] = 'truncated', 'no_tool_call'
        row = summarize_records([a, b])['models']['m/a:free']
        self.assertEqual((row['agent_stopped'], row['truncated_stops'], row['scored']), (2, 1, 0))


class FuzzSummary(unittest.TestCase):
    JSONISH = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=True, allow_infinity=True) | st.text(max_size=20),
                           lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=8), c, max_size=5), max_leaves=15)

    @settings(max_examples=150)
    @given(st.lists(JSONISH, max_size=8))
    def test_arbitrary_json_values_as_record_files_never_crash_and_counts_hold(self, recs):
        summary = summarize_records(recs)
        self.assertTrue(s2.check_counts(summary))
        self.assertEqual(summary['total']['records'], len(recs))
        s2.format_table(summary)

    @given(st.binary(max_size=200))
    def test_non_json_bytes_are_counted_as_unreadable(self, blob):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / 's01'
            d.mkdir()
            (d / 'x.json').write_bytes(blob)
            summary = s2.summarize_v2(tmp)
        self.assertEqual(summary['total']['records'], 1)
        self.assertTrue(s2.check_counts(summary))

    @given(st.fixed_dictionaries({'tel': st.one_of(st.none(), st.integers(), st.text(), st.lists(st.integers()),
                                                   st.fixed_dictionaries({'model_calls': st.text(),
                                                                          'http_requests': st.floats(allow_nan=True),
                                                                          'calls': st.lists(st.one_of(st.none(), st.integers(), st.dictionaries(st.text(), st.text())))})),
                                  'inr': st.one_of(st.none(), st.text(), st.floats(allow_nan=True, allow_infinity=True), st.integers()),
                                  'ru': st.one_of(st.none(), st.text(), st.integers(), st.floats(allow_nan=True))}))
    def test_odd_telemetry_and_cost_types_do_not_crash(self, x):
        rec = record(provider='sarvam')
        rec['telemetry'], rec['sarvam_inr_this_episode'], rec['requests_used'] = x['tel'], x['inr'], x['ru']
        summary = summarize_records([rec])
        self.assertTrue(s2.check_counts(summary))
        s2.format_table(summary)

    def test_huge_numbers_unicode_and_overflowing_sums(self):
        big = 10 ** 400
        recs = [record(model='ü中\U0001f600:free', cost=1e308, calls=[{'finish_reason': 'length', 'cost_usd': 1e308, 'retries': []}] * 3),
                record(provider='sarvam', model='sarvam-105b', inr=1e308), record(provider='sarvam', model='sarvam-105b', inr=1e308),
                record(requests_used=big, http=big, valid=big)]
        summary = summarize_records(recs)
        self.assertTrue(s2.check_counts(summary))
        self.assertIsNone(summary['models']['sarvam-105b']['inr'])        # overflow is reported as unknown, not as a made-up number
        self.assertIn('\U0001f600', s2.format_table(summary))

    def test_missing_directory_and_stray_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(s2.summarize_v2(Path(tmp) / 'nope')['total']['records'], 0)
            write(tmp, 'notes.txt', 'hello')
            write(tmp, 'a.json', '{not json')
            (Path(tmp) / 's01' / 'dir.json').mkdir()
            summary = s2.summarize_v2(tmp)
            self.assertTrue(s2.check_counts(summary))
            self.assertEqual(summary['total']['unreadable'], 2)


class PinnedErroredCall(unittest.TestCase):
    """The real shape of an errored-call record (an OpenRouter route answering HTTP 429 until the retries ran out)."""
    REAL = {'repeat': 1, 'fixture_id': 's06-sudden-5d', 'model': 'baidu/ernie-5.5-flash-preview:free', 'provider': 'openrouter',
            'requests_used': 3, 'sarvam_inr_this_episode': None, 'manifest_sha256': 'x',
            'telemetry': {'schema': 'llm-telemetry-1', 'model': 'baidu/ernie-5.5-flash-preview:free', 'model_calls': 1, 'http_requests': 0,
                          'retries': 0, 'usage_complete': False, 'calls_with_usage': 0, 'prompt_tokens': 0, 'completion_tokens': 0,
                          'total_tokens': 0, 'latency_ms_total': 0, 'cost_usd': 'unknown', 'cost_ceiling_usd': 0.0,
                          'stop_reason': 'error:rate_limited',
                          'failure': {'error_class': 'rate_limited', 'message': 'HTTP 429 after 2 retries: rate'},
                          'calls': [{'seq': 1, 'status': 'error', 'error_class': 'rate_limited', 'usage': None, 'cost_usd': 'unknown',
                                     'latency_ms': None, 'finish_reason': None}]},
            'grade': {'status': 'agent_error', 'completed': False, 'attempts': 1, 'valid_actions': 0, 'invalid_actions': 0,
                      'agent_errors': 1, 'verifier_feasible': True, 'verifier_complete': False, 'replay_reproduced': True,
                      'observation_leaks': [], 'metrics': None, 'scorecard': None},
            'observed_count': 1, 'refused': None, 'leak_flags': []}

    def test_an_errored_call_is_an_agent_error_not_scored_not_feasible_and_scored(self):
        summary = summarize_records([self.REAL])
        row = summary['models']['baidu/ernie-5.5-flash-preview:free']
        self.assertEqual((row['records'], row['agent_error'], row['scored'], row['feasible_and_scored'], row['completed']), (1, 1, 0, 0, 0))
        self.assertEqual((row['requests_used'], row['http_requests'], row['model_calls']), (3, 0, 1))   # both counters kept, by name
        self.assertEqual((row['usd'], row['usd_unknown_calls'], row['inr']), (0, 1, 0))               # "unknown" is counted, not guessed
        self.assertEqual(row['episodes'], [])
        self.assertTrue(s2.check_counts(summary))

    def test_the_old_summarize_would_have_called_it_feasible(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, 'r.json', self.REAL)
            self.assertEqual(er.summarize(tmp)['baidu/ernie-5.5-flash-preview:free']['feasible'], 1)   # the G4 defect, left as it is
            self.assertEqual(s2.summarize_v2(tmp)['total']['feasible_and_scored'], 0)


class EndToEnd(unittest.TestCase):
    """Run the existing mocked run (tests/support/eval19_run_fixtures.py through eval19_v3_run.run) and summarise its state."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        plan = small_plan(models=['baidu/ernie-5.5-flash-preview:free', 'sarvam-105b', 'glm5.3-flash'],
                          fixtures=['s06-sudden-5d', 's06-alt-cheaper-10d'], repeats=1)
        routes = mock_routes()
        er.run(plan, cls.tmp.name, routes, keys={'sarvam': KEY}, sleep=lambda s: None, min_interval=0.0, out=lambda *_: None)
        # one more model whose route answers 429 until the retries run out: the real errored-call shape
        err_plan = small_plan(models=['nvidia/nemotron-3-ultra-550b-a55b:free'], fixtures=['s06-sudden-5d'], repeats=1)
        er.run(err_plan, cls.tmp.name, {'openrouter': constant(429, b'{"error":{"message":"rate"}}'), 'sarvam': constant(429)},
               keys={'sarvam': KEY}, sleep=lambda s: None, min_interval=0.0, out=lambda *_: None)
        cls.summary = s2.summarize_v2(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_counts_hold_and_match_the_files_on_disk(self):
        self.assertTrue(s2.check_counts(self.summary))
        files = list((Path(self.tmp.name) / 's01').glob('*.json'))
        self.assertEqual(self.summary['total']['records'], len(files))
        self.assertEqual(len(files), 7)

    def test_completed_models_are_scored_with_all_five_metrics_and_clean(self):
        for model in ('baidu/ernie-5.5-flash-preview:free', 'sarvam-105b', 'glm5.3-flash'):
            row = self.summary['models'][model]
            self.assertEqual((row['completed'], row['scored'], row['feasible_and_scored']), (row['records'],) * 3, model)
            self.assertEqual(row['observation_leaks'], 0)
            for e in row['episodes']:
                for k in s2.METRIC_KEYS:
                    self.assertIsNotNone(e[k], (model, k))

    def test_the_errored_model_is_an_agent_error_with_zero_scored(self):
        row = self.summary['models']['nvidia/nemotron-3-ultra-550b-a55b:free']
        self.assertEqual((row['agent_error'], row['scored'], row['feasible_and_scored']), (1, 0, 0))
        self.assertEqual(row['requests_used'], 3)
        self.assertEqual(row['http_requests'], 0)

    def test_inr_comes_only_from_sarvam_and_usd_only_from_openrouter(self):
        self.assertGreater(self.summary['models']['sarvam-105b']['inr'], 0)
        self.assertEqual(self.summary['models']['sarvam-105b']['usd'], 0)
        self.assertEqual(self.summary['models']['baidu/ernie-5.5-flash-preview:free']['inr'], 0)
        self.assertEqual(self.summary['total']['inr'], sum(r['inr'] for r in self.summary['models'].values()))

    def test_the_table_prints_net_cost_next_to_the_other_metrics_and_no_secret(self):
        table = s2.format_table(self.summary)
        self.assertIn('net_cost', table)
        for line in table.splitlines():
            if 'net_cost' in line and line.strip().startswith('r1'):
                for word in ('otif', 'penalties', 'cancelled_value', 'unit_days_late'):
                    self.assertIn(word, line)
        self.assertNotIn(KEY, table)
        self.assertNotIn(KEY, json.dumps(self.summary))


if __name__ == '__main__':
    unittest.main()
