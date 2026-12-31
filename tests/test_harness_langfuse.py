"""Tests for harness_langfuse (Langfuse export of Pi harness episodes). No network, no keys, a fake Langfuse client.

Traceability:
  one generation per model call and one tool observation per tool result, scores from the run row ..... Property
  same episode, same trace id; a different step, a different id ............................................ Property
  the NVIDIA route is never built or sent, however it is named ............................................ Property, Fuzz
  a hidden-key name, another fixture's name or a caller private string in the log refuses the plan ......... Leak
  secret-looking strings never reach the client ........................................................... Leak
  garbage logs and rows never raise from export_episode and never half-send ............................... Fuzz
  tracing off sends nothing; a Langfuse failure costs nothing .............................................. Fuzz
  every episode of a run is matched to its own log and exported once, through the real export code ........ E2E
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from support import tracing_fixtures as tf
from support.fuzz import json_blobs

from supplychainworld import harness_langfuse as hl
from supplychainworld import tracing as t1

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import harness_langfuse_export as script  # noqa: E402


def call(i, name='commit_recovery'):
    return {'type': 'toolCall', 'id': 'call-%d' % i, 'name': 'mcp__world__' + name, 'arguments': {'quantity': i}}


def log_records(n_calls=3, extra_user=''):
    recs = [{'type': 'session', 'timestamp': '2026-12-31T13:01:55.093Z'},
            {'type': 'message', 'message': {'role': 'system', 'content': '', 'sections': {'preamble': 'You run a small plant.', 'rules': 'Act with tools.'}}},
            {'type': 'message', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'First observation: {"day": 1}' + extra_user}]}}]
    for i in range(n_calls):
        recs.append({'type': 'message', 'message': {'role': 'assistant', 'content': [call(i)], 'usage': {'input': 100 + i, 'output': 10},
                                                   'stopReason': 'toolUse', 'durationMs': 50}})
        recs.append({'type': 'message', 'message': {'role': 'toolResult', 'toolCallId': 'call-%d' % i, 'toolName': 'mcp__world__commit_recovery',
                                                    'content': [{'type': 'text', 'text': json.dumps({'accepted': i != 1, 'reason': None if i != 1 else 'budget',
                                                                                                     'observation': {'last_outcome': {'category': 'x'}}})}]}})
    recs.append({'type': 'message', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Done.'}], 'usage': {'input': 120, 'output': 5}}})
    return recs


def write_log(folder, recs, name='s.jsonl'):
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / name).write_text('\n'.join(json.dumps(r) for r in recs) + '\n')
    return Path(folder)


def row(model='glm5.3-flash', provider='sarvam', fixture='s07-sudden-5d', repeat=1, kind='episode', arm='mgr_s01', n_requests=4, utc='2026-12-31T13:05:00Z'):
    return {'arm': arm, 'fixture_id': fixture, 'inr': 1.5, 'kind': kind, 'model': model, 'provider': provider, 'repeat': repeat, 'requests': n_requests,
            'request_log': [{'prompt_tokens': 7000 + i, 'completion_tokens': 9, 'latency_ms': 100, 'status': 200, 'finish_reason': 'tool_calls', 'cut': False}
                            for i in range(n_requests)],
            'row': {'completed': True, 'feasible': True, 'replay': True, 'invalid_actions': 0, 'leaks': 0, 'metrics': {'net_cost': 30, 'otif_orders_met': 0.5}},
            'manager': {'stop': 'complete', 'decisions_asked': 3}, 'utc': utc}


class Property(unittest.TestCase):
    def test_one_generation_per_model_call_one_tool_per_result_and_scores_from_the_row(self):
        with tempfile.TemporaryDirectory() as d:
            plan = hl.build_plan(hl.read_session(write_log(d, log_records(3))), row(), run_label='run-x', config_sha256='ab' * 32)
        kinds = [c['type'] for c in plan['children']]
        self.assertEqual(kinds.count('generation'), 4)
        self.assertEqual(kinds.count('tool'), 3)
        gen = [c for c in plan['children'] if c['type'] == 'generation']
        self.assertTrue(all(g['model'] == 'glm5.3-flash' for g in gen))
        self.assertEqual(gen[0]['usage_details'], {'input': 7000, 'output': 9})
        self.assertEqual([c['level'] for c in plan['children'] if c['type'] == 'tool'], [None, 'WARNING', None])
        names = {s['name']: s['value'] for s in plan['scores']}
        self.assertEqual(names['verifier_feasible'], 1.0)
        self.assertEqual(names['metric_net_cost'], 30.0)
        self.assertIn('arm:mgr_s01', plan['tags'])
        self.assertIn('harness:' + 'ab' * 6, plan['tags'])
        self.assertTrue(plan['root']['name'].endswith('glm5.3-flash'))

    def test_same_episode_same_trace_id_and_any_other_step_another(self):
        ids = {hl.trace_id_for('r', ('m', 'f', 1, 'episode', a)) for a in ('bare', 'mgr_s01', 'mgr_neutral')}
        self.assertEqual(len(ids), 3)
        self.assertEqual(hl.trace_id_for('r', ('m', 'f', 1, 'episode', 'bare')), hl.trace_id_for('r', ('m', 'f', 1, 'episode', 'bare')))
        self.assertNotEqual(hl.trace_id_for('r1', ('m',)), hl.trace_id_for('r2', ('m',)))

    def test_the_generation_shows_the_system_prompt_the_first_message_and_a_bounded_window(self):
        with tempfile.TemporaryDirectory() as d:
            plan = hl.build_plan(hl.read_session(write_log(d, log_records(30))), row(n_requests=31))
        last = [c for c in plan['children'] if c['type'] == 'generation'][-1]
        self.assertEqual(last['input'][0]['role'], 'system')
        self.assertIn('You run a small plant.', last['input'][0]['content'])
        self.assertEqual(last['input'][1]['role'], 'user')
        self.assertLessEqual(len(last['input']), 2 + 2 * hl.WINDOW_EXCHANGES)

    @settings(max_examples=40)
    @given(st.sampled_from(['nvidia', 'NVIDIA', 'sarvam', 'openrouter']), st.sampled_from(['nvidia/nemotron-3-ultra-550b-a55b:free', 'NVIDIA/x', 'glm5.3-flash']))
    def test_the_nvidia_route_is_never_built_however_it_is_named(self, provider, model):
        with tempfile.TemporaryDirectory() as d:
            session = hl.read_session(write_log(d, log_records(1)))
            if hl._is_nvidia(provider, model):
                with self.assertRaises(hl.NotExported):
                    hl.build_plan(session, row(model=model, provider=provider))
            else:
                hl.build_plan(session, row(model=model, provider=provider))


class Leak(unittest.TestCase):
    def build(self, extra, **kw):
        with tempfile.TemporaryDirectory() as d:
            return hl.build_plan(hl.read_session(write_log(d, log_records(2, extra))), row(), **kw)

    def test_a_hidden_key_name_in_what_the_model_saw_refuses_the_plan(self):
        with self.assertRaises(t1.TraceLeakError):
            self.build(' delayed_arrival_day')

    def test_another_fixtures_name_or_a_private_string_refuses_the_plan(self):
        with self.assertRaises(t1.TraceLeakError):
            self.build(' s07-multitier-cancel-10d', private_strings=['s07-multitier-cancel-10d'])
        with self.assertRaises(t1.TraceLeakError):
            self.build(' zebra-secret', private_strings=['zebra-secret'])

    def test_the_fixtures_own_name_in_what_the_model_saw_refuses_the_plan(self):
        with self.assertRaises(t1.TraceLeakError):
            self.build(' s07-sudden-5d')

    def test_secret_looking_strings_are_replaced_before_anything_is_sent(self):
        plan = self.build(' sk-or-PLANTED-3 Bearer PLANTED.4 sk-lf-PLANTED-1')
        text = json.dumps(plan)
        for s in ('sk-or-PLANTED-3', 'PLANTED.4', 'sk-lf-PLANTED-1'):
            self.assertNotIn(s, text)


class Fuzz(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(st.lists(json_blobs, max_size=8), json_blobs)
    def test_garbage_logs_and_rows_never_raise_and_never_half_send(self, recs, r):
        client = tf.FakeClient()
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / 's.jsonl').write_text('\n'.join(json.dumps(x) for x in recs) + '\n{torn')
            res = hl.export_episode(folder, r if isinstance(r, dict) else {}, client, propagate=tf.fake_propagate)
        self.assertIn('exported', res)
        if not res['exported']:
            self.assertEqual(client.events, [])

    def test_tracing_off_sends_nothing(self):
        self.assertEqual(hl.export_episode('/nowhere', row(), None), {'exported': False, 'reason': 'tracing off'})

    def test_a_client_that_fails_costs_nothing(self):
        class Boom(tf.FakeClient):
            def start_as_current_observation(self, **kw):
                raise RuntimeError('langfuse down sk-lf-SECRET')
        with tempfile.TemporaryDirectory() as d:
            res = hl.export_episode(hl.read_session(write_log(d, log_records(1))), row(), Boom(), propagate=tf.fake_propagate)
        self.assertEqual(res, {'exported': False, 'reason': 'error', 'error_class': 'RuntimeError'})

    def test_a_missing_or_oversized_log_is_refused_cleanly(self):
        with self.assertRaises(hl.NotExported):
            hl.read_session('/nonexistent/path')
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.jsonl').write_text('')
            (Path(d) / 'b.jsonl').write_text('')
            with self.assertRaises(hl.NotExported):
                hl.read_session(d)


class E2E(unittest.TestCase):
    def test_every_episode_is_matched_to_its_own_log_and_exported_once_and_nvidia_is_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            diag = Path(d)
            rows = [row(arm='bare', repeat=1, utc='2026-12-31T13:03:00Z'), row(arm='mgr_s01', repeat=1, utc='2026-12-31T13:06:00Z'),
                    row(model='nvidia/nemotron-3-ultra-550b-a55b:free', provider='nvidia', utc='2026-12-31T13:07:00Z')]
            # an aborted first try of the second step (a restart) sits beside its real log with the same key; the later one is the episode
            for name, ts in (('ep0001-glm5_3_flash-episode-s07-sudden-5d-r1-100', '2026-12-31T13:01:00.000Z'),
                             ('ep0002-glm5_3_flash-episode-s07-sudden-5d-r1-100', '2026-12-31T13:04:00.000Z'),
                             ('ep0002-glm5_3_flash-episode-s07-sudden-5d-r1-200', '2026-12-31T13:05:00.000Z')):
                recs = log_records(1, ' ' + name.split('-')[0])
                recs[0]['timestamp'] = ts
                write_log(diag / name, recs)
            matched = script.match(rows, sorted(diag.glob('ep*')))
            self.assertEqual({k: v.name for k, v in matched.items()},
                             {0: 'ep0001-glm5_3_flash-episode-s07-sudden-5d-r1-100', 1: 'ep0002-glm5_3_flash-episode-s07-sudden-5d-r1-200'})
            client = tf.FakeClient()
            sent = [hl.export_episode(hl.read_session(matched[n]), rows[n], client, run_label='run-x', propagate=tf.fake_propagate) for n in matched]
            self.assertTrue(all(s['exported'] for s in sent))
            self.assertEqual(len({s['trace_id'] for s in sent}), 2)
            self.assertEqual(client.flushes, 2)
            self.assertEqual(hl.export_episode(d, rows[2], client, propagate=tf.fake_propagate)['reason'], 'not sent')
            self.assertEqual(client.flushes, 2)

    def test_folder_names_parse_back_to_their_key(self):
        self.assertEqual(script.folder_key(Path('ep0011-glm5_3_flash-episode-s07-multitier-cancel-10d-r1-14603')),
                         ('glm5_3_flash', 'episode', 's07-multitier-cancel-10d', '1'))
        self.assertEqual(script.folder_key(Path('ep0001-glm5_3_flash-probe-s07-sudden-5d-r0-14603')), ('glm5_3_flash', 'probe', 's07-sudden-5d', '0'))
        self.assertIsNone(script.folder_key(Path('junk')))


if __name__ == '__main__':
    unittest.main()
