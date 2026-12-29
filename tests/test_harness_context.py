"""Issue #58: the context package builder and the harness-owned state record.

Property tests first: the record equals the world's complete view after every step of generated action sequences; every built
package holds only agent-visible fields; switches off equal the v0.7 text. Then fuzz (malformed, repeated, out-of-order, huge,
hostile observations leave the record unchanged), then an end-to-end episode through the real Pi runner, the real world, the
shim's request hook, the independent checker and replay. No real model call.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import eval19 as ev
from supplychainworld import eval19_v5 as ev5
from supplychainworld import harness_config as hc
from supplychainworld import harness_context as hx
from supplychainworld import world_mcp_v8 as w

FIXTURE = w.fixture_by_id('s07-sudden-5d')
OTHER = [f for f in w.v7.demo.load_fixtures() if f['fixture_id'] != FIXTURE['fixture_id']] if hasattr(w.v7, 'demo') else []
SLOW = settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))

idx = st.one_of(st.integers(-3, 30), st.just(True), st.just(None), st.text(max_size=6), st.floats(allow_nan=False, allow_infinity=False))
action_ids = st.one_of(st.none(), st.sampled_from(['a1', 'a2', 'a3']), st.text(max_size=6))


@st.composite
def calls(draw):
    tool = draw(st.sampled_from(['read_state', 'read_recovery_offers', 'read_scorecard', 'commit_recovery', 'release_production',
                                 'advance_day', 'advance_day', 'release_production', 'nonsense']))
    args = {}
    if tool == 'commit_recovery':
        args = {'choice': draw(st.sampled_from(['expedite', 'alternate', 'other', 5, None])), 'quantity': draw(idx)}
    elif tool == 'release_production':
        args = {'quantity': draw(idx)}
    elif tool == 'read_state':
        args = draw(st.one_of(st.just({}), st.fixed_dictionaries({'section': st.sampled_from(['state', 'rules', 'tools', 'all', 'zzz'])})))
    aid = draw(action_ids)
    if aid is not None and tool in ('commit_recovery', 'release_production', 'advance_day'):
        args = dict(args, action_id=aid)
    return tool, args


def drive(seq, switches=None):
    """Run a sequence through the real world session, feeding every reply to a builder. Yields (session, builder) after each step."""
    s = w.WorldSessionV8(FIXTURE)
    b = hx.ContextBuilder(switches or {'state_record': 'on'}, fixture_id=FIXTURE['fixture_id'])
    b.observe(s.initial_observation())
    yield s, b
    for tool, args in seq:
        text = s.call(tool, args)
        if '"observation"' in text:
            b.observe_reply(text)
        yield s, b


class RecordEqualsWorld(unittest.TestCase):
    @SLOW
    @given(st.lists(calls(), max_size=30))
    def test_the_record_equals_the_complete_view_after_every_step(self, seq):
        for s, b in drive(seq):
            self.assertTrue(b.record.matches(s._runner.view()))

    def test_a_whole_scripted_episode(self):
        from supplychainworld.agent_runner_v7 import ObservableRunnerV7, scripted_policy_v7
        from supplychainworld.dynamic_demo_v7 import factory
        t = ObservableRunnerV7(factory(FIXTURE, [])()).run(scripted_policy_v7('combo_on_alert'))
        seq = [(a['tool'], a['arguments']) for a in t['attempts']]
        n = 0
        for s, b in drive(seq):
            self.assertTrue(b.record.matches(s._runner.view()))
            n += 1
        self.assertEqual(n, len(seq) + 1)

    @SLOW
    @given(st.lists(calls(), max_size=20))
    def test_a_repeated_answer_changes_nothing(self, seq):
        s = w.WorldSessionV8(FIXTURE)
        b = hx.ContextBuilder({'state_record': 'on'})
        b.observe(s.initial_observation())
        for tool, args in seq:
            text = s.call(tool, args)
            if '"observation"' not in text:
                continue
            b.observe_reply(text)
            before = b.record.digest()
            self.assertFalse(b.observe_reply(text))                # the same answer again: not applied, no error
            self.assertEqual(b.record.digest(), before)


plain = st.recursive(st.one_of(st.none(), st.booleans(), st.integers(-5, 5), st.text(max_size=3)),
                     lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(st.text(max_size=3), c, max_size=4)), max_leaves=14)


class ApplyAgreesWithTheWorldsDiff(unittest.TestCase):
    """The record's own apply code against the world's diff code on arbitrary values, so keys that S01 never removes or
    lists that never shrink are still covered (the world sequences alone leave those branches untested)."""

    @SLOW
    @given(st.dictionaries(st.text(max_size=3), plain, max_size=5), st.dictionaries(st.text(max_size=3), plain, max_size=5))
    def test_applying_the_diff_gives_the_new_value_exactly(self, old, new):
        from supplychainworld.agent_runner_v7 import diff_node
        if hx._same(old, new):
            return
        node = diff_node(old, new)
        self.assertTrue(hx._same(hx._apply(old, node), new))

    def test_each_kind_of_change_by_hand(self):
        self.assertEqual(hx._apply({'a': 1, 'b': 2}, {'removed': ['b']}), {'a': 1})
        self.assertEqual(hx._apply({'a': 1}, {'added': {'c': 3}}), {'a': 1, 'c': 3})
        self.assertEqual(hx._apply([1, 2], {'append': [3], 'items': {'0': 9}}), [9, 2, 3])
        self.assertEqual(hx._apply({'a': [1]}, {'changed': {'a': {'append': [2]}}}), {'a': [1, 2]})
        for bad in ({'removed': ['zz']}, {'added': {'a': 1}}, {'changed': {'zz': 1}}, {'items': {'5': 1}}, {'append': 5}, {}, {'x': 1},
                    {'replace': 1, 'added': {}}):
            with self.assertRaises(hx.StateRecordError):
                hx._apply({'a': 1}, bad) if isinstance(bad, dict) and 'items' not in bad and 'append' not in bad else hx._apply([1], bad)


class PackagesHoldOnlyWhatTheAgentSaw(unittest.TestCase):
    @SLOW
    @given(st.lists(calls(), max_size=25), st.sampled_from(['v0.7_prompt', 'v0.8_package']))
    def test_every_built_package_has_only_view_fields_and_no_private_text(self, seq, package):
        sw = {'state_record': 'on', 'context_package': package}
        for s, b in drive(seq, sw):
            for text in (b.first_prompt(), b.resume_prompt()):
                self.assertEqual(hx.scan_package(text, FIXTURE['fixture_id']), [])
                payload = text[text.index('{'):]
                obs = json.loads(payload)
                obs = obs['observation'] if 'observation' in obs else obs['sections']['state']
                self.assertEqual(set(obs), {'mode', 'step', *hx.VIEW_KEYS})
                self.assertTrue(b.record.matches({k: obs[k] for k in hx.VIEW_KEYS}) or obs['step'] == 0)

    def test_the_hidden_keys_are_not_in_the_view_the_world_gives(self):
        s = w.WorldSessionV8(FIXTURE)
        text = json.dumps(s.initial_observation())
        self.assertEqual(hx.scan_package(text, FIXTURE['fixture_id']), [])
        self.assertEqual(set(hx.HIDDEN_KEYS), set(ev5.HIDDEN_KEYS))
        self.assertEqual(set(hx.PRIVATE_MARKERS), set(ev.PRIVATE_MARKERS))

    @given(st.sampled_from(sorted(set(hx.PRIVATE_MARKERS) | set(hx.HIDDEN_KEYS))), st.sampled_from(['first', 'resume']))
    def test_a_package_that_would_carry_something_hidden_is_refused_not_returned(self, marker, kind):
        s = w.WorldSessionV8(FIXTURE)
        b = hx.ContextBuilder({'state_record': 'on'}, fixture_id=FIXTURE['fixture_id'])
        obs = s.initial_observation()
        obs['state'] = dict(obs['state'], **{marker: 1})        # a world bug or a hostile server puts a hidden key in the view
        b.observe(obs)
        with self.assertRaises(hx.ContextLeak):
            (b.first_prompt if kind == 'first' else b.resume_prompt)()

    def test_the_fixture_name_and_known_private_strings_are_caught_too(self):
        self.assertTrue(hx.scan_package('x ' + FIXTURE['fixture_id'], FIXTURE['fixture_id']))
        self.assertTrue(hx.scan_package('the secret-plan-7', None, ('secret-plan-7',)))
        self.assertEqual(hx.scan_package('clean', FIXTURE['fixture_id'], ('secret-plan-7',)), [])
        self.assertTrue(hx.scan_package(object()) == ['not serialisable, so not scannable'])


class ReviewFindings(unittest.TestCase):
    """Found by a fresh read-only reviewer; each is pinned here."""

    def test_escaped_and_differently_cased_names_are_found(self):
        fid = 'S01-fixture-x'
        for text in ('{"m": "\\u006fracle=5"}', '{"m": "hand_\\u006cedger"}', '{"m": "ORACLE"}', '{"m": "S01\\u002dfixture-x"}',
                     '{"messages": [{"content": "{\\"oracle\\": 1}"}]}', '{"k\\u0065y": "known_wrong"}'):
            self.assertTrue(hx.scan_package(text, fid), text)
        self.assertEqual(hx.scan_package('{"m": "all clear"}', fid), [])

    @given(st.sampled_from(sorted(set(hx.PRIVATE_MARKERS) | set(hx.HIDDEN_KEYS))), st.booleans(), st.booleans())
    def test_any_marker_in_any_spelling_is_found_in_a_request(self, marker, upper, escape):
        name = marker.upper() if upper else marker
        if escape:
            name = ''.join('\\u%04x' % ord(c) if i % 2 == 0 else c for i, c in enumerate(name))
        with tempfile.TemporaryDirectory() as d:
            log = hx.PackageLog(Path(d) / 'p.jsonl')
            self.assertTrue(log.request_hook(('{"messages": [{"content": "x %s y"}]}' % name).encode()))

    def test_bodies_that_cannot_be_read_as_the_model_reads_them_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            log = hx.PackageLog(Path(d) / 'p.jsonl')
            for raw in (b'\xff\xfe{"a": 1}', '{"a": "oracle"}'.encode('utf-16'), b'not json', b'', b'[1, 2'):
                self.assertTrue(log.request_hook(raw), raw)
            self.assertEqual(log.request_hook(b'{"a": 1}'), [])
            recs = [json.loads(line) for line in (Path(d) / 'p.jsonl').read_text().splitlines()]
            self.assertTrue(all('text' not in r for r in recs[:-1]))     # refused bodies are kept by hash only

    def test_a_private_string_is_never_written_in_a_problem_or_the_log(self):
        secret = 'SECRET-VALUE-123'
        with tempfile.TemporaryDirectory() as d:
            log = hx.PackageLog(Path(d) / 'p.jsonl', private_strings=(secret,))
            problems = log.request_hook(('{"m": "%s"}' % secret).encode())
            self.assertEqual(problems, ['contains private string #0'])
            self.assertNotIn(secret, (Path(d) / 'p.jsonl').read_text())
        s = w.WorldSessionV8(FIXTURE)
        b = hx.ContextBuilder({'state_record': 'on'}, private_strings=(secret,))
        obs = s.initial_observation()
        obs['state'] = dict(obs['state'], note=secret)
        b.observe(obs)
        with self.assertRaises(hx.ContextLeak) as ctx:
            b.first_prompt()
        self.assertNotIn(secret, str(ctx.exception))

    def test_concurrent_requests_cannot_slip_past_a_leaking_one(self):
        import threading
        import urllib.error
        import urllib.request
        from supplychainworld import harness_model_shim as hm
        from test_harness_model_shim import Edge, reply
        edge = Edge(lambda req, n: reply(content='x', usage={'prompt_tokens': 5, 'completion_tokens': 1}))
        support.fresh_ledger()
        with tempfile.TemporaryDirectory() as led, tempfile.TemporaryDirectory() as d:
            log = hx.PackageLog(Path(d) / 'p.jsonl')
            shim = hm.ModelShim(hm.Plan([{'id': 'vendor/model-a:free', 'provider': 'openrouter'}]), {'openrouter': edge},
                                keys={'openrouter': 'real-key-held-by-python'}, min_interval=0, sleep=lambda s: None, ledger_dir=led)
            with hm.ShimServer(shim, request_hook=log.request_hook) as f:
                codes = []

                def post(content):
                    body = json.dumps({'model': 'vendor/model-a:free', 'messages': [{'role': 'user', 'content': content}]}).encode()
                    req = urllib.request.Request(f.base_url + '/chat/completions', data=body, headers={'Authorization': 'Bearer ' + f.token})
                    try:
                        codes.append((content, urllib.request.urlopen(req).status))
                    except urllib.error.HTTPError as exc:
                        codes.append((content, exc.code))
                threads = [threading.Thread(target=post, args=(c,)) for c in ['ok1', 'oracle=5', 'ok2', 'ok3'] * 3]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            for content, code in codes:
                if content == 'oracle=5':
                    self.assertEqual(code, 409)
            sent = [json.loads(r['body'])['messages'][0]['content'] for r in edge.requests]
            self.assertNotIn('oracle=5', sent)                           # the leaking request never reached the model
            self.assertEqual(sum(1 for c, k in codes if k == 200), len(edge.requests))


class SwitchesOffEqualV07(unittest.TestCase):
    @SLOW
    @given(st.lists(calls(), max_size=15))
    def test_the_default_prompts_are_the_v07_text_byte_for_byte(self, seq):
        """Compared with what v0.7's own tracker holds (the loop's _base_message text), not with a formula of ours."""
        from supplychainworld.agent_runner_v7 import ViewTracker
        s = w.WorldSessionV8(FIXTURE)
        b = hx.ContextBuilder({'state_record': 'on'})
        tracker = ViewTracker()
        first = s.initial_observation()
        b.observe(first)
        views = [tracker.update(first)]
        self.assertEqual(b.first_prompt(), 'Initial observation: ' + json.dumps({'observation': first}))
        for tool, args in seq:
            text = s.call(tool, args)
            if '"observation"' not in text:
                continue
            obs = json.loads(text)['observation']
            if b.observe_reply(text):
                views.append(tracker.update(obs))
            k = len(views) - 1
            v07 = ('Complete view as of step %d. Older messages were dropped; the changes below apply to this view: ' % k
                   + json.dumps({'observation': {'mode': 'full', 'step': k, **views[k]}}))
            self.assertEqual(b.resume_prompt(), v07)

    def test_with_state_record_off_only_the_first_observation_is_kept(self):
        s = w.WorldSessionV8(FIXTURE)
        b = hx.ContextBuilder({})
        b.observe(s.initial_observation())
        text = s.call('advance_day', {})
        self.assertFalse(b.observe_reply(text))
        self.assertEqual(b.record.step, 0)
        self.assertEqual(b.first_prompt(), 'Initial observation: ' + json.dumps({'observation': s.initial_observation()}))
        with self.assertRaises(hx.StateRecordError):
            b.resume_prompt()

    def test_the_package_switch_needs_the_record_and_is_part_of_the_hash(self):
        with self.assertRaises(ValueError):
            hx.ContextBuilder({'context_package': 'v0.8_package'})
        base = hc.config_hash(hc.build_config())
        self.assertNotEqual(base, hc.config_hash(hc.build_config({'state_record': 'on'})))
        self.assertNotEqual(base, hc.config_hash(hc.build_config({'state_record': 'on', 'context_package': 'v0.8_package'})))
        self.assertEqual(hc.build_config()['arm'], 'pi_bare')
        self.assertEqual(hc.build_config({'state_record': 'on'})['arm'], 'pi_custom')

    def test_the_v08_package_is_one_labelled_package_with_only_the_state_section(self):
        s = w.WorldSessionV8(FIXTURE)
        b = hx.ContextBuilder({'state_record': 'on', 'context_package': 'v0.8_package'})
        b.observe(s.initial_observation())
        pkg = json.loads(b.first_prompt())
        self.assertEqual(pkg['package'], hx.PACKAGE_SCHEMA)
        self.assertEqual(set(pkg['sections']), set(hx.SECTIONS))
        self.assertEqual(pkg['sections']['state'], s.initial_observation())


junk = st.recursive(st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False), st.text(max_size=8)),
                    lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(st.text(max_size=6), c, max_size=4)), max_leaves=12)
node_keys = st.sampled_from(sorted(hx.NODE_KEYS) + ['bogus'])


class RecordFuzz(unittest.TestCase):
    def fresh(self):
        s = w.WorldSessionV8(FIXTURE)
        r = hx.StateRecord()
        r.update(s.initial_observation())
        return s, r

    @SLOW
    @given(junk)
    def test_garbage_is_refused_and_the_record_is_unchanged(self, obs):
        s, r = self.fresh()
        before = r.digest(), r.step
        try:
            r.update(obs)
        except hx.StateRecordError:
            pass
        else:                                         # accepted only if it really was a valid next observation
            self.assertEqual(r.step, before[1] + 1)
            return
        self.assertEqual((r.digest(), r.step), before)

    @SLOW
    @given(st.dictionaries(node_keys, junk, max_size=3), st.sampled_from(['state', 'rules', 'tools']))
    def test_malformed_changes_inside_a_real_delta_never_half_apply(self, node, section):
        s, r = self.fresh()
        text = s.call('advance_day', {})
        obs = json.loads(text)['observation']
        obs = copy.deepcopy(obs)
        obs['changes'][section] = node
        before = r.digest()
        try:
            r.update(obs)
        except hx.StateRecordError:
            self.assertEqual((r.digest(), r.step), (before, 0))

    def test_out_of_order_duplicated_and_replayed_observations(self):
        s, r = self.fresh()
        o1 = json.loads(s.call('advance_day', {}))['observation']
        o2 = json.loads(s.call('advance_day', {}))['observation']
        before = r.digest()
        with self.assertRaises(hx.StateRecordError):
            r.update(o2)                              # skipped a step
        self.assertEqual(r.digest(), before)
        self.assertTrue(r.update(o1))
        self.assertFalse(r.update(o1))                # a verbatim repeat is fine and changes nothing
        tampered = copy.deepcopy(o1)
        tampered['clock'] = {'day': 99}
        with self.assertRaises(hx.StateRecordError):
            r.update(tampered)                        # the same step with different content is not
        self.assertTrue(r.update(o2))
        self.assertFalse(r.update(o1))                # an old answer repeated verbatim is still only a repeat
        for bad in ({'mode': 'full', 'step': 0}, {'step': True}, None, [], 5):
            with self.assertRaises(hx.StateRecordError):
                r.update(bad)

    def test_deep_and_huge_changes_are_bounded(self):
        s, r = self.fresh()
        deep = {'replace': 1}
        for _ in range(hx.MAX_DEPTH + 20):
            deep = {'changed': {'x': deep}}
        obs = {'mode': 'delta', 'step': 1, 'clock': r.full()['clock'], 'last_outcome': None, 'changes': {'state': deep}}
        with self.assertRaises(hx.StateRecordError):
            r.update(obs)
        big = {'mode': 'delta', 'step': 1, 'clock': r.full()['clock'], 'last_outcome': None,
               'changes': {'rules': {'replace': {'blob': 'x' * 5_000_000}}}}
        self.assertTrue(r.update(big))                # large is allowed; it is plain data
        self.assertEqual(len(r.full()['rules']['blob']), 5_000_000)

    def test_replies_without_an_observation_are_refused(self):
        s, r = self.fresh()
        for text in ('not json', '[]', '{}', '{"observation": 5}', json.dumps({'accepted': False, 'reason': 'x'})):
            with self.assertRaises(hx.StateRecordError):
                r.feed_reply(text)
        self.assertEqual(r.step, 0)

    def test_the_record_hands_out_copies(self):
        s, r = self.fresh()
        v = r.full()
        v['state'] = 'tampered'
        self.assertNotEqual(r.full()['state'], 'tampered')
        i = r.initial_observation()
        i['state'] = 'tampered'
        self.assertNotEqual(r.initial_observation()['state'], 'tampered')


class PackageLogTests(unittest.TestCase):
    def test_packages_and_requests_are_logged_and_a_leaky_request_is_logged_by_hash_only(self):
        with tempfile.TemporaryDirectory() as d:
            log = hx.PackageLog(Path(d) / 'packages.jsonl', FIXTURE['fixture_id'])
            s = w.WorldSessionV8(FIXTURE)
            b = hx.ContextBuilder({'state_record': 'on', 'context_package': 'v0.8_package'}, log=log, fixture_id=FIXTURE['fixture_id'])
            b.observe(s.initial_observation())
            b.first_prompt()
            self.assertEqual(log.request_hook(b'{"messages": []}'), [])
            self.assertEqual(log.request_hook(b'{"x": "delayed_arrival_day"}'), ["contains 'delayed_arrival_day'"])
            recs = [json.loads(line) for line in (Path(d) / 'packages.jsonl').read_text().splitlines()]
            self.assertEqual([r['what'] for r in recs], ['package', 'model_request', 'model_request'])
            self.assertEqual([r['n'] for r in recs], [1, 2, 3])
            self.assertIn('text', recs[1])
            self.assertNotIn('text', recs[2])
            self.assertIn('problems', recs[2])
            self.assertEqual(recs[0]['sha256'], hx.sha256_text(recs[0]['text']))


class Independence(unittest.TestCase):
    def test_the_module_imports_no_world_runner_or_checker_code(self):
        import ast
        src = Path(hx.__file__).read_text()
        names = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.ImportFrom) and node.level:
                names |= {node.module} if node.module else {a.name for a in node.names}
        self.assertTrue(names <= {'harness_config'}, names)


if __name__ == '__main__':
    unittest.main()
