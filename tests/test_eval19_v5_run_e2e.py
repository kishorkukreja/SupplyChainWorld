"""End-to-end: the eval19-5 run through the real script entry points, adapters, guards, runner, independent v0.7 checker and replay, with
mocked provider transports at the network edge. No network, no key. Also tests the refusals of the live script.

Traceability (acceptance criteria of docs/eval19-v5-plan.md):
  all 60 episodes complete, verify, replay, leak free ............................ FullRun.test_all_sixty_...
  models run one after another, Sarvam and OpenRouter alternating ................ FullRun.test_the_models_run_...
  Sarvam cap and request caps never exceeded ..................................... FullRun, SharedLedger, ResumeAfterAStop
  OpenRouter paid ids refused .................................................... FuzzRun (fuzz file), ScriptEntry
  a model cut at max_tokens recovers through the length-aware nudge .............. CutModel
  no secret in the state directory ............................................... FullRun, ScriptEntry
  per-model runner shares the ledger ............................................. SharedLedger, ScriptEntry
  stop with a time, lift and re-queue ............................................ StopAndLift
  plan check refuses an edited frozen file ....................................... fuzz file MalformedInputs, ScriptEntry
  tracing with the model tag ..................................................... Tracing
"""
import contextlib
import functools
import io
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import support  # noqa: F401
from support.eval19_v5_fixtures import cut_reply
from support.eval19_v5_run_fixtures import KEY, constant, full_plan, mock_routes, small_plan
from support.tracing_fixtures import FakeClient

from supplychainworld import eval19_v5_run as er
from supplychainworld import eval19_v5_summary as sm
from supplychainworld import llm_adapter_v2 as lv2
from supplychainworld import sarvam_adapter as sa

ROOT = Path(__file__).resolve().parents[1]


def run_plan(plan, state, routes, **kw):
    kw.setdefault('keys', {'sarvam': KEY})
    kw.setdefault('out', lambda *_: None)
    return er.run(plan, state, routes, sleep=lambda s: None, min_interval=0.0, **kw)


def records(state):
    return {p.name: json.loads(p.read_text()) for p in sorted((Path(state) / 's01').glob('*.json'))}


class FullRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.routes = mock_routes()
        cls.plan = full_plan()
        cls.lines = []
        cls.summary = run_plan(cls.plan, cls.tmp.name, cls.routes, out=cls.lines.append)
        cls.recs = records(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_sixty_episodes_run_complete_feasible_replayed_and_leak_free(self):
        self.assertEqual(len(self.recs), 60)
        for name, r in self.recs.items():
            self.assertNotIn('not_run', r, name)
            g = r['grade']
            self.assertEqual(g['status'], 'complete', name)
            self.assertTrue(g['verifier_feasible'] and g['replay_reproduced'] and g['verifier_complete'], name)
            self.assertEqual(g['observation_leaks'], [], name)
            self.assertEqual(g['hard_violation_codes'], [], name)

    def test_the_models_run_one_after_another_in_roster_order_alternating_the_routes(self):
        order = [line.split(' ')[0] for line in self.lines]
        blocks = [m for i, m in enumerate(order) if i == 0 or order[i - 1] != m]
        self.assertEqual(blocks, [m['id'] for m in self.plan['models']])
        self.assertEqual([order.count(m['id']) for m in self.plan['models']], [10] * 6)
        providers = [next(m['provider'] for m in self.plan['models'] if m['id'] == b) for b in blocks]
        self.assertEqual(providers, ['sarvam', 'openrouter'] * 3)

    def test_each_model_gets_every_scenario_twice(self):
        counts = {}
        for r in self.recs.values():
            counts[(r['model'], r['fixture_id'])] = counts.get((r['model'], r['fixture_id']), 0) + 1
        self.assertEqual(len(counts), 6 * 5)
        self.assertTrue(all(v == 2 for v in counts.values()))

    def test_sarvam_spend_is_positive_below_the_cap_and_openrouter_is_free_and_request_caps_hold(self):
        self.assertGreater(self.summary['sarvam_inr_spent_total'], 0)
        self.assertLessEqual(self.summary['sarvam_inr_spent_total'], sa.CAP_INR)
        self.assertLessEqual(self.summary['requests']['openrouter'], er.OPENROUTER_REQUEST_CAP)
        self.assertLessEqual(self.summary['requests']['sarvam'], er.SARVAM_REQUEST_CAP)
        for r in self.recs.values():
            if r['provider'] == 'openrouter':
                self.assertEqual(r['telemetry']['cost_usd'], 0, r['model'])
                self.assertIsNone(r['sarvam_inr_this_episode'])
            else:
                self.assertGreater(r['sarvam_inr_this_episode'], 0)

    def test_every_route_only_saw_its_own_models_and_the_openrouter_route_only_free_ids(self):
        seen = {p: {json.loads(b)['model'] for b in routes.bodies} for p, routes in self.routes.items()}
        self.assertEqual(seen['openrouter'], {m['id'] for m in self.plan['models'] if m['provider'] == 'openrouter'})
        self.assertEqual(seen['sarvam'], {m['id'] for m in self.plan['models'] if m['provider'] == 'sarvam'})
        self.assertTrue(all(i.endswith(':free') for i in seen['openrouter']))

    def test_what_the_model_was_sent_is_the_v07_prompt_and_deltas_and_carries_nothing_hidden(self):
        body = json.loads(self.routes['openrouter'].bodies[-1])
        self.assertIn('mode "delta"', body['messages'][0]['content'])
        self.assertEqual(body['temperature'], 0.0)
        for text in self.routes['openrouter'].bodies + self.routes['sarvam'].bodies:
            self.assertNotIn('delay_outcome', text)
            self.assertNotIn('s07-', text)

    def test_no_secret_is_written_anywhere_in_the_state_directory(self):
        for p in Path(self.tmp.name).rglob('*'):
            if p.is_file():
                self.assertNotIn(KEY, p.read_text(), p.name)

    def test_a_second_run_does_nothing_and_sends_nothing(self):
        sent = {p: len(t.bodies) for p, t in self.routes.items()}
        again = run_plan(self.plan, self.tmp.name, self.routes)
        self.assertEqual(again['episodes_run_now'], 0)
        self.assertEqual(sent, {p: len(t.bodies) for p, t in self.routes.items()})

    def test_the_summary_counts_every_episode_as_scored_and_the_scenario_rules_read_improved_on_the_mock(self):
        s = sm.summarize(self.tmp.name)
        self.assertTrue(all(r['records'] == 10 and r['scored'] == 10 and r['not_run'] == 0 for r in s['general']['models'].values()))
        self.assertEqual(s['general']['total']['scored'], 60)
        v = s['comparison_to_run_3']
        self.assertEqual(v['C1_completed_episodes'], {'run_3': 40, 'this_run': 50, 'verdict': 'improved'})
        self.assertEqual(v['C5_zero_quantity']['verdict'], 'pass')
        self.assertEqual(v['integrity_gate']['verdict'], 'pass')
        self.assertEqual(s['general']['models']['recursive/flint-v1.0:free']['inr'], 0)        # USD and INR are kept apart
        self.assertGreater(s['general']['models']['sarvam-105b']['inr'], 0)
        self.assertIn('scenario changes against eval19-3', sm.format_table(s))


class ResumeAfterAStop(unittest.TestCase):
    def test_a_stopped_run_continues_to_the_same_records_as_an_uninterrupted_one(self):
        plan = small_plan(fixtures={'s07-sudden-5d'})
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            run_plan(plan, a, mock_routes())
            first = run_plan(plan, b, mock_routes(), limit=5)
            self.assertEqual(first['episodes_run_now'], 5)
            run_plan(plan, b, mock_routes())
            ra, rb = records(a), records(b)
            self.assertEqual(sorted(ra), sorted(rb))
            for k in ra:
                self.assertEqual(ra[k]['grade'], rb[k]['grade'], k)
                self.assertEqual(ra[k]['requests_used'], rb[k]['requests_used'], k)

    def test_a_restart_cannot_exceed_the_sarvam_cap_or_request_cap(self):
        plan = small_plan(models={'sarvam-105b'}, fixtures={'s07-sudden-5d'})
        with tempfile.TemporaryDirectory() as d:
            first = run_plan(plan, d, mock_routes(), cap_inr=0.002)
            second = run_plan(plan, d, mock_routes(), cap_inr=0.002)
            self.assertLessEqual(second['sarvam_inr_spent_total'], 0.002 + 1e-9)
            self.assertEqual(first['requests'], second['requests'])

    def test_the_request_cap_is_kept_across_restarts_and_runs_out_cleanly(self):
        plan = small_plan(models={'recursive/flint-v1.0:free'}, fixtures={'s07-sudden-5d'})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(er, 'OPENROUTER_REQUEST_CAP', 15):
            run_plan(plan, d, mock_routes())
            recs = records(d)
            self.assertLessEqual(sum(r.get('requests_used', 0) for r in recs.values()), 15)
            self.assertTrue(any('allowance exhausted' in r.get('not_run', '') for r in recs.values()))
            used = json.loads((Path(d) / 'progress.json').read_text())['requests']['openrouter']
            run_plan(plan, d, mock_routes())
            self.assertEqual(json.loads((Path(d) / 'progress.json').read_text())['requests']['openrouter'], used)


class SharedLedger(unittest.TestCase):
    def test_per_model_runs_share_one_inr_ledger_and_one_request_ledger_per_route(self):
        plan = small_plan(models={'sarvam-105b', 'glm5.3-flash'}, fixtures={'s07-sudden-5d'}, repeats=1)
        with tempfile.TemporaryDirectory() as d:
            a = run_plan(plan, d, mock_routes(), only_models=['sarvam-105b'])
            b = run_plan(plan, d, mock_routes(), only_models=['glm5.3-flash'])
            self.assertEqual(a['episodes_run_now'] + b['episodes_run_now'], 2)
            self.assertGreater(b['sarvam_inr_spent_total'], a['sarvam_inr_spent_total'])
            ledger = [json.loads(x) for x in (Path(d) / 'sarvam_spend.jsonl').read_text().splitlines()]
            self.assertEqual({r['model'] for r in ledger}, {'sarvam-105b', 'glm5.3-flash'})
            self.assertGreater(b['requests']['sarvam'], a['requests']['sarvam'])
            self.assertEqual(b['sarvam_inr_spent_total'], round(sum(r.get('cost_inr', 0) for r in ledger if r['kind'] == 'settle'), 6))
            self.assertEqual(json.loads((Path(d) / 'plan_used.json').read_text())['plan_sha256'], plan['plan_sha256'])

    def test_the_cap_is_one_cap_for_the_whole_run_the_second_model_finds_it_used_up(self):
        plan = small_plan(models={'sarvam-105b', 'glm5.3-flash'}, fixtures={'s07-sudden-5d'}, repeats=1)
        with tempfile.TemporaryDirectory() as d:
            probe = run_plan(plan, d + '/probe', mock_routes(), only_models=['sarvam-105b'])
            cap = probe['sarvam_inr_spent_total'] * 1.5
            run_plan(plan, d + '/real', mock_routes(), cap_inr=cap, only_models=['sarvam-105b'])
            second = run_plan(plan, d + '/real', mock_routes(), cap_inr=cap, only_models=['glm5.3-flash'])
            self.assertLessEqual(second['sarvam_inr_spent_total'], cap + 1e-9)
            rec = records(d + '/real')
            self.assertTrue(any(r['model'] == 'glm5.3-flash' and ('Sarvam stop' in r.get('not_run', '') or r['grade']['status'] != 'complete')
                                for r in rec.values()))


class CutModel(unittest.TestCase):
    def test_a_model_cut_at_max_tokens_recovers_through_the_length_aware_nudge_in_every_episode_on_both_routes(self):
        plan = small_plan(models={'glm5.3-flash', 'recursive/flint-v1.0:free'}, repeats=1)
        for route in ('openrouter', 'sarvam'):
            routes = mock_routes()
            inner = routes[route]

            def model(request, inner=inner):
                body = json.loads(request['body'])
                if len(body['messages']) == 2:        # system + first view: the first call of an episode is cut (the retry has a nudge)
                    return cut_reply(body['max_tokens'])
                return inner(request)
            routes[route] = model
            routes[route].bodies = inner.bodies
            with self.subTest(route=route), tempfile.TemporaryDirectory() as d:
                run_plan(plan, d, routes)
                recs = [r for r in records(d).values() if r['provider'] == route]
                self.assertEqual(len(recs), 5)
                for r in recs:
                    self.assertEqual(r['grade']['status'], 'complete', r['fixture_id'])
                    self.assertGreaterEqual(r['telemetry']['truncated_replies'], 1)
                    self.assertEqual(r['telemetry']['max_tokens_by_call'][:2], [4096, 8192])
                    self.assertFalse(r['grade']['scenario_change_counts']['lost_to_output_cap'])
                s = sm.summarize(d)
                mine = {r['model'] for r in recs}
                self.assertTrue(all(row['cut_replies'] >= 5 and row['lost_to_output_cap'] == 0
                                    for m, row in s['scenario_counts'].items() if m in mine))

    def test_a_model_that_is_always_cut_is_lost_to_the_cap_and_counted_not_scored(self):
        plan = small_plan(models={'sarvam-105b'}, fixtures={'s07-sudden-5d'}, repeats=1)
        routes = mock_routes()
        routes['sarvam'] = lambda request: cut_reply(json.loads(request['body'])['max_tokens'])
        with tempfile.TemporaryDirectory() as d:
            summary = run_plan(plan, d, routes)
            (rec,) = records(d).values()
            self.assertEqual(rec['grade']['status'], 'agent_stopped')
            self.assertEqual(rec['telemetry']['stop_reason'], 'truncated')
            s = sm.summarize(d)
            row = s['scenario_counts']['sarvam-105b']
            self.assertEqual((row['lost_to_output_cap'], row['truncated_stops'], row['scored'], row['no_attempts']), (1, 1, 0, 1))
            self.assertEqual(s['general']['models']['sarvam-105b']['scored'], 0)
        # worst case per decision stays bounded: 1 + 2 cut nudges calls, not an endless loop; and the reservation used the raised cap
        self.assertLessEqual(summary['requests']['sarvam'], 3)


class StopAndLift(unittest.TestCase):
    def test_a_stop_is_stored_with_its_time_and_a_later_resume_can_lift_it_and_run_the_episodes_again(self):
        plan = small_plan(models={'recursive/flint-v1.0:free'}, fixtures={'s07-sudden-5d', 's07-warned-delayed-10d'}, repeats=1)
        t0 = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            first = run_plan(plan, d, {'openrouter': constant(429), 'sarvam': constant(500)}, now=lambda: t0)
            self.assertEqual(first['stopped']['recursive/flint-v1.0:free']['at_utc'], '2026-11-29T09:00:00Z')
            self.assertTrue(all('not_run' in r or r['grade']['status'] != 'complete' for r in records(d).values()))
            # too early to lift: the stop stands and nothing is sent
            routes = mock_routes()
            early = run_plan(plan, d, routes, now=lambda: t0 + timedelta(hours=1), lift_stops_after_hours=6)
            self.assertEqual((early['episodes_run_now'], early['stops_lifted_at_start'], len(routes['openrouter'].bodies)), (0, [], 0))
            # old enough: lifted, the not-run records are queued again and now run
            late = run_plan(plan, d, routes, now=lambda: t0 + timedelta(hours=7), lift_stops_after_hours=6)
            self.assertEqual(late['stops_lifted_at_start'], ['recursive/flint-v1.0:free'])
            recs = records(d)
            self.assertEqual(late['episodes_run_now'], 2)
            self.assertTrue(all(r.get('grade', {}).get('status') == 'complete' for r in recs.values()), [r.get('grade', {}).get('status') for r in recs.values()])
            self.assertEqual(late['stopped'], {})
            kept = sorted(p.name for p in (Path(d) / 'lifted').glob('*.json'))       # the failed records are kept, never deleted
            self.assertEqual(len(kept), 2)


class Tracing(unittest.TestCase):
    def test_each_finished_episode_is_exported_once_with_the_model_tag_and_no_key_is_sent(self):
        plan = small_plan(models={'sarvam-105b', 'recursive/flint-v1.0:free'}, fixtures={'s07-sudden-5d'}, repeats=1)
        client = FakeClient()
        with tempfile.TemporaryDirectory() as d:
            from support.tracing_fixtures import fake_propagate
            from supplychainworld import tracing_v2
            real = tracing_v2.export_plan
            with mock.patch.object(tracing_v2, 'export_plan', lambda plan_, client_, propagate=None: real(plan_, client_, propagate=fake_propagate)):
                run_plan(plan, d, mock_routes(), trace_client=client)
            recs = records(d)
        self.assertEqual(len(recs), 2)
        self.assertTrue(all(r['trace'].get('exported') for r in recs.values()), [r['trace'] for r in recs.values()])
        names = sorted(e['kw']['name'] for e in client.events if e['kw']['as_type'] == 'agent')
        self.assertEqual(names, ['run-s01-episode-recursive/flint-v1.0:free', 'run-s01-episode-sarvam-105b'])
        self.assertNotIn(KEY, json.dumps(client.events, default=str) + json.dumps(client.scores, default=str))
        self.assertTrue(any(s['comment'] == 'independent v0.7 checker' for s in client.scores))


class CheckCommand(unittest.TestCase):
    def test_the_live_check_makes_one_call_per_model_asks_for_the_raised_cap_and_records_spend(self):
        seen = []

        def ping(request):
            body = json.loads(request['body'])
            seen.append((body['model'], body['max_tokens']))
            msg = {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'c', 'type': 'function',
                                                                         'function': {'name': 'ping', 'arguments': '{}'}}]}
            return 200, {}, json.dumps({'choices': [{'message': msg, 'finish_reason': 'tool_calls'}],
                                        'usage': {'prompt_tokens': 50, 'completion_tokens': 5, 'total_tokens': 55}}).encode()
        with tempfile.TemporaryDirectory() as d:
            res = er.check_models(d, {'openrouter': ping, 'sarvam': ping}, keys={'sarvam': KEY}, sleep=lambda s: None)
            self.assertEqual([m['id'] for m in er.load_roster()], list(res))
            self.assertTrue(all(r['http'] == 200 and r['tool_call'] for r in res.values()), res)
            self.assertEqual(len(seen), 6)
            self.assertTrue(all(mt == lv2.DEFAULT_CEILING_TOKENS for _, mt in seen))
            saved = (Path(d) / 'check_v5.json').read_text()
            self.assertGreater(json.loads(saved)['inr_spent'], 0)
            self.assertNotIn(KEY, saved)
            odd = er.check_models(d + '/x', {'openrouter': ping, 'sarvam': ping}, ['openai/gpt-4o'], sleep=lambda s: None)
            self.assertEqual(odd['openai/gpt-4o']['http'], 'not_in_roster')
        self.assertEqual(len(seen), 6)


def load_script():
    spec = importlib.util.spec_from_file_location('run_eval19_v5_script', ROOT / 'scripts' / 'run_eval19_v5.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ScriptEntry(unittest.TestCase):
    """The same entry points the owner uses: scripts/run_eval19_v5.py. Transports are mocked at the network edge only."""

    def run_script(self, *args, env=None):
        e = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
        e.pop('SARVAM_API_KEY', None)
        e.update(env or {})
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / 'run_eval19_v5.py'), *args], capture_output=True, text=True,
                              env=e, timeout=300)

    def test_run_and_check_refuse_without_the_live_flag(self):
        with tempfile.TemporaryDirectory() as d:
            for cmd in ('run', 'check'):
                r = self.run_script(cmd, '--state', d)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('--live', r.stderr + r.stdout)
            self.assertFalse((Path(d) / 's01').exists())

    def test_run_refuses_when_the_plan_is_missing_or_uncommitted_even_with_live(self):
        with tempfile.TemporaryDirectory() as d:
            missing = self.run_script('run', '--state', d, '--live', '--plan', str(Path(d) / 'nope.json'))
            self.assertNotEqual(missing.returncode, 0)
            plan = Path(d) / 'plan.json'
            plan.write_text(json.dumps(full_plan()))
            untracked = self.run_script('run', '--state', d, '--live', '--plan', str(plan), env={'SARVAM_API_KEY': KEY})
            self.assertNotEqual(untracked.returncode, 0)
            self.assertIn('not committed', untracked.stderr + untracked.stdout)
            self.assertFalse((Path(d) / 's01').exists())
            self.assertNotIn(KEY, untracked.stdout + untracked.stderr)

    def test_run_refuses_an_edited_frozen_file_and_an_unknown_model_and_a_missing_key(self):
        script = load_script()
        with tempfile.TemporaryDirectory() as d:
            p = full_plan()
            p['harness_sha256']['src/supplychainworld/llm_adapter_v2.py'] = '0' * 64
            p['plan_sha256'] = er.sha_plan(p)
            path = Path(d) / 'plan.json'
            path.write_text(json.dumps(p))
            with self.assertRaises(er.PreflightError):
                script.preflight(path)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('SARVAM_API_KEY', None)
            with self.assertRaises(er.PreflightError):
                script.keys_for(full_plan(), None)
            with self.assertRaises(er.PreflightError):
                script.keys_for(full_plan(), 'sarvam-105b')
            self.assertEqual(script.keys_for(full_plan(), 'recursive/flint-v1.0:free'), {})      # an OpenRouter model needs no Sarvam key

    def test_the_plan_command_writes_a_plan_that_passes_the_checks_and_calls_no_model(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / 'plan.json'
            r = self.run_script('plan', '--out', str(out))
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(out.read_text())
            er.check_plan(plan)
            self.assertEqual(plan['episodes_total'], 60)
            self.assertFalse(er.git_committed_clean(out))

    def test_run_model_through_the_script_shares_the_ledger_prints_no_key_and_summary_reads_it(self):
        script = load_script()
        plan = small_plan(models={'sarvam-105b', 'glm5.3-flash', 'recursive/flint-v1.0:free'}, fixtures={'s07-sudden-5d'}, repeats=1)
        routes = mock_routes()
        real_run = er.run
        with tempfile.TemporaryDirectory() as d:
            planfile = Path(d) / 'plan.json'
            planfile.write_text(json.dumps(plan))
            state = str(Path(d) / 'state')
            out = io.StringIO()
            with mock.patch.dict(os.environ, {'SARVAM_API_KEY': KEY}), \
                    mock.patch.object(script, 'live_transport', side_effect=[routes['openrouter'], routes['sarvam']] * 4), \
                    mock.patch.object(script, 'preflight', lambda p: json.loads(Path(p).read_text())), \
                    mock.patch.object(script.er, 'run', functools.partial(real_run, sleep=lambda s: None, min_interval=0.0, out=lambda *_: None)), \
                    contextlib.redirect_stdout(out):
                for model in ('sarvam-105b', 'glm5.3-flash', 'recursive/flint-v1.0:free'):
                    self.assertEqual(script.main(['run', '--state', state, '--live', '--plan', str(planfile), '--model', model]), 0)
                self.assertEqual(script.main(['summary', '--state', state]), 0)
                self.assertEqual(script.main(['summary', '--state', state, '--json']), 0)
            text = out.getvalue()
            self.assertNotIn(KEY, text)
            self.assertIn('scenario changes against eval19-3', text)
            self.assertEqual(len(records(state)), 3)
            ledger = (Path(state) / 'sarvam_spend.jsonl').read_text()
            self.assertIn('sarvam-105b', ledger)
            self.assertIn('glm5.3-flash', ledger)
            for p in Path(state).rglob('*'):
                if p.is_file():
                    self.assertNotIn(KEY, p.read_text(), p.name)
            with self.assertRaises(SystemExit):
                script.main(['run', '--state', state, '--live', '--plan', str(planfile), '--model', 'openai/gpt-4o'])


if __name__ == '__main__':
    unittest.main()
