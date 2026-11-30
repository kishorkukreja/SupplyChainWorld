"""Tests for tracing_v2 (the model tag and the model in the trace name). No network, no keys, a fake Langfuse client.

Traceability:
  identical to tracing v1 except name, tag, schema label (and an optional score comment) .... Property.test_the_plan_differs_from_version_1_only_...
  name is `run-s01-episode-<model>`, tag is `model:<model>`, both safe ASCII of bounded size ... Property.test_any_model_id_...
  secrets in a model id never reach the client; a private string is refused ................. Fuzz
  never raises, never half-sends .................................................................. Fuzz.test_garbage_...
  every episode of a v0.7 run is exported once, with the model tag, through the real agent ... E2E
  same recorded run exported twice is one trace, and the id equals the version 1 id ............ E2E
"""
import copy
import json
import unittest

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from support import tracing_fixtures as tf
from support.eval19_v5_fixtures import MODEL, PolicyModelV5
from support.fuzz import json_blobs

from supplychainworld import eval19 as ev
from supplychainworld import eval19_v5 as e5
from supplychainworld import tracing as t1
from supplychainworld import tracing_v2 as t2

KEY_LIKE = 'sk-or-'
PLANTED = ('sk-lf-PLANTED-1', 'pk-lf-PLANTED-2', 'sk-or-PLANTED-3', 'Bearer PLANTED.4')


def v5_episode(model=MODEL):
    f = {x['fixture_id']: x for x in e5.load_fixtures()}['s07-warned-delayed-10d']
    g = ev.Guard(PolicyModelV5(), sleep=lambda s: None, min_interval=0.0)
    g.model, g.phase = model, 's01'
    raw = e5.run_s01_episode(f, model, g, sleep=lambda s: None)
    return raw, e5.grade_s01(f, raw)


class Property(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eps = tf.episodes()
        cls.v5 = v5_episode()

    @settings(max_examples=60)
    @given(st.text(max_size=300))
    def test_any_model_id_gives_a_safe_bounded_ascii_name_and_tag(self, model):
        name, tag = t2.trace_name(model), t2.model_tag(model)
        self.assertTrue(name.startswith('run-s01-episode-') and tag.startswith('model:'))
        for s in (name, tag):
            self.assertTrue(s.isascii() and all(32 <= ord(c) < 127 for c in s))
            self.assertLessEqual(len(s), 160)

    @settings(max_examples=30, deadline=None)
    @given(st.integers(0, 24), st.text(alphabet='abcdefghijklmnopqrstuvwxyz0123456789/:.-_', min_size=1, max_size=40))
    def test_the_plan_differs_from_version_1_only_in_name_tag_and_schema(self, i, model):
        _, raw, grade = copy.deepcopy(self.eps[i])
        raw['model'] = model
        a, b = t1.build_trace_plan(raw, grade, run_label='x'), t2.build_trace_plan(raw, grade, run_label='x')
        self.assertEqual(b['trace_id'], a['trace_id'])
        self.assertEqual(b['tags'], a['tags'] + ['model:' + model])
        self.assertEqual(b['root']['name'], 'run-s01-episode-' + model)
        self.assertEqual(b['schema'], 'scw-trace-plan-2')
        a2, b2 = copy.deepcopy(a), copy.deepcopy(b)
        for p in (a2, b2):
            for k in ('schema', 'tags'):
                p.pop(k)
            p['root'].pop('name')
        self.assertEqual(a2, b2)

    def test_the_checker_label_changes_one_score_comment_and_nothing_else(self):
        raw, grade = self.v5
        a, b = t2.build_trace_plan(raw, grade), t2.build_trace_plan(raw, grade, checker_label='independent v0.7 checker')
        self.assertEqual([s['comment'] for s in a['scores'] if s['name'] == 'verifier_feasible'], ['independent v0.6 checker'])
        self.assertEqual([s['comment'] for s in b['scores'] if s['name'] == 'verifier_feasible'], ['independent v0.7 checker'])
        self.assertEqual([s for s in a['scores'] if s['name'] != 'verifier_feasible'],
                         [s for s in b['scores'] if s['name'] != 'verifier_feasible'])


class Fuzz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eps = tf.episodes()

    @given(st.sampled_from(PLANTED), st.sampled_from(['prefix', 'suffix', 'middle']))
    def test_a_secret_in_a_model_id_never_reaches_the_client(self, secret, where):
        _, raw, grade = copy.deepcopy(self.eps[0])
        raw['model'] = {'prefix': secret + 'x/model', 'suffix': 'x/model' + secret, 'middle': 'x/' + secret + '/m'}[where]
        client = tf.FakeClient()
        res = t2.trace_episode(raw, grade, client, propagate=tf.fake_propagate)
        sent = json.dumps(client.events, default=str) + json.dumps(client.scores, default=str) + json.dumps(tf.FakeClient.last_propagate, default=str)
        self.assertNotIn(secret.split(' ')[-1], sent)
        self.assertTrue(res['exported'])

    def test_a_private_string_in_the_model_id_is_refused_and_nothing_is_sent(self):
        _, raw, grade = copy.deepcopy(self.eps[0])
        raw['model'] = 'org/scenario-secret-name'
        client = tf.FakeClient()
        with self.assertRaises(t2.TraceLeakError):
            t2.build_trace_plan(raw, grade, private_strings=['scenario-secret-name'])
        res = t2.trace_episode(raw, grade, client, private_strings=['scenario-secret-name'], propagate=tf.fake_propagate)
        self.assertEqual((res['exported'], res['reason'], res['error_class']), (False, 'error', 'TraceLeakError'))
        self.assertEqual((client.events, client.scores, client.flushes), ([], [], 0))

    @settings(max_examples=60)
    @given(st.data())
    def test_garbage_in_the_record_never_raises_and_never_half_sends(self, data):
        _, raw, grade = copy.deepcopy(data.draw(st.sampled_from(self.eps)))
        target = data.draw(st.sampled_from([raw, raw['transcript'], raw['manifest'], grade, raw['telemetry']]))
        for key in data.draw(st.lists(st.sampled_from(list(target)), max_size=3)):
            if data.draw(st.booleans()):
                target.pop(key, None)
            else:
                target[key] = data.draw(json_blobs)
        client = tf.FakeClient()
        res = t2.trace_episode(raw, grade, client, propagate=tf.fake_propagate)
        if res['exported']:
            self.assertEqual(client.flushes, 1)
        else:
            self.assertEqual(client.flushes, 0)
            self.assertTrue(set(res) <= {'exported', 'reason', 'error_class'})

    def test_off_by_default_and_a_client_that_raises_is_swallowed(self):
        raw, grade = v5_episode()
        self.assertEqual(t2.trace_episode(raw, grade, None)['reason'], 'tracing off')
        self.assertIsNone(t2.tracing_client({}))

        class Boom:
            def start_as_current_observation(self, **kw):
                raise RuntimeError('boom sk-lf-SECRET-9')
        res = t2.trace_episode(raw, grade, Boom(), propagate=tf.fake_propagate)
        self.assertEqual(res, {'exported': False, 'reason': 'error', 'error_class': 'RuntimeError'})


class E2E(unittest.TestCase):
    def test_a_v07_episode_from_the_real_runner_is_exported_with_the_model_tag_and_name(self):
        for model in ('baidu/ernie-5.5-flash-preview:free', 'recursive/flint-v1.0:free'):
            raw, grade = v5_episode(model)
            client = tf.FakeClient()
            res = t2.trace_episode(raw, grade, client, run_label='eval19-5/r1', propagate=tf.fake_propagate,
                                   checker_label='independent v0.7 checker')
            self.assertTrue(res['exported'])
            root, *kids = client.events
            self.assertEqual(root['kw']['name'], 'run-s01-episode-' + model)
            self.assertIn('model:' + model, tf.FakeClient.last_propagate['tags'])
            self.assertEqual(tf.FakeClient.last_propagate['trace_name'], 'run-s01-episode-' + model)
            self.assertEqual(sum(1 for k in kids if k['kw']['as_type'] == 'tool'), len(raw['transcript']['attempts']))
            self.assertEqual(client.flushes, 1)
            self.assertTrue(any(s['name'] == 'verifier_feasible' and s['comment'] == 'independent v0.7 checker' for s in client.scores))
            blob = json.dumps(client.events, default=str)
            self.assertNotIn('delay_outcome', blob)
            self.assertNotIn(KEY_LIKE, json.dumps(tf.FakeClient.last_propagate))

    def test_the_same_run_exported_twice_is_one_trace_and_has_the_version_1_id(self):
        raw, grade = v5_episode()
        ids = [t2.trace_episode(raw, grade, tf.FakeClient(), run_label='r', propagate=tf.fake_propagate)['trace_id'] for _ in range(2)]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(ids[0], t1.trace_id_for(raw, 'r'))


if __name__ == '__main__':
    unittest.main()
