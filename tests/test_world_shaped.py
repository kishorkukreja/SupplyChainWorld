"""Issue #75: trimmed read output (switch output_shaping) and the check that the world server and the switches agree.

Property tests first, then fuzz, then a whole episode through real Pi. The shaped server changes only the text of a whole-view
read_state reply; the transcript the checker reads, every action reply and every observation stay the v0.8 ones.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_context as hx
from supplychainworld import harness_standin as hs
from supplychainworld import world_mcp_shaped as ws
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v8 import replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_context import calls
from test_harness_pi_runtime import need_pi
from test_harness_context_pi import tool_results

FIXTURE = w.fixture_by_id('s07-sudden-5d')
SLOW = settings(max_examples=50, deadline=None, suppress_health_check=list(HealthCheck))
ROOT = Path(__file__).resolve().parents[1]


def both(seq):
    a, b = w.WorldSessionV8(FIXTURE), ws.ShapedWorldSession(FIXTURE)
    for tool, args in seq:
        yield tool, args, a.call(tool, args), b.call(tool, args)
    return


def whole_view(tool, args):
    return tool == 'read_state' and isinstance(args, dict) and args.get('section', 'all') == 'all' and not set(args) - {'section'}


class ShapedEqualsPlainExceptTheTrim(unittest.TestCase):
    @SLOW
    @given(st.lists(calls(), max_size=25))
    def test_only_a_whole_view_read_differs_and_only_by_the_conventions(self, seq):
        for tool, args, plain, shaped in both(seq):
            if not whole_view(tool, args):
                self.assertEqual(plain, shaped, (tool, args))
                continue
            p, s = json.loads(plain), json.loads(shaped)
            if p.get('accepted') is not True or 'data' not in p:
                self.assertEqual(plain, shaped)
                continue
            self.assertEqual(s['observation'], p['observation'])
            conv = p['data']['rules'].pop('conventions')
            self.assertEqual(s['data']['rules'].pop('conventions'), {'omitted': ws.OMITTED_NOTE})
            self.assertEqual(s, p)                                  # everything else equal
            self.assertLess(len(shaped), len(plain))
            self.assertGreater(len(conv), 0)

    @SLOW
    @given(st.lists(calls(), max_size=25))
    def test_the_transcript_and_the_checker_cannot_tell_them_apart(self, seq):
        a, b = w.WorldSessionV8(FIXTURE), ws.ShapedWorldSession(FIXTURE)
        for tool, args in seq:
            a.call(tool, args)
            b.call(tool, args)
        self.assertEqual(json.dumps(a.transcript(), sort_keys=True), json.dumps(b.transcript(), sort_keys=True))

    @SLOW
    @given(st.lists(calls(), max_size=20))
    def test_no_fact_is_out_of_reach_the_rules_section_gives_the_conventions_in_full(self, seq):
        a, b = w.WorldSessionV8(FIXTURE), ws.ShapedWorldSession(FIXTURE)
        for tool, args in seq:
            a.call(tool, args)
            b.call(tool, args)
        plain = json.loads(a.call('read_state', {'section': 'rules'}))
        shaped = json.loads(b.call('read_state', {'section': 'rules'}))
        if plain.get('accepted') is True:
            self.assertEqual(plain['data'], shaped['data'])
            self.assertIn('statements', shaped['data']['conventions'])
        # and the trimmed whole view plus the rules section is everything the plain whole view had
        whole = json.loads(b.call('read_state', {}))
        if whole.get('accepted') is True and shaped.get('accepted') is True:
            whole['data']['rules']['conventions'] = shaped['data']['conventions']
            self.assertEqual(whole['data'], json.loads(a.call('read_state', {}))['data'])

    @SLOW
    @given(st.lists(calls(), max_size=25))
    def test_the_state_record_still_equals_the_view_from_shaped_replies(self, seq):
        s = ws.ShapedWorldSession(FIXTURE)
        b = hx.ContextBuilder({'state_record': 'on'}, fixture_id=FIXTURE['fixture_id'])
        b.observe(s.initial_observation())
        for tool, args in seq:
            text = s.call(tool, args)
            if '"observation"' in text:
                b.observe_reply(text)
            self.assertTrue(b.record.matches(s._runner.view()))

    @SLOW
    @given(st.lists(calls(), max_size=15))
    def test_no_private_text_in_any_shaped_reply(self, seq):
        s = ws.ShapedWorldSession(FIXTURE)
        for tool, args in seq:
            self.assertEqual(hx.scan_package(s.call(tool, args), FIXTURE['fixture_id']), [])

    def test_the_whole_view_reply_is_about_half_the_size(self):
        a, b = w.WorldSessionV8(FIXTURE), ws.ShapedWorldSession(FIXTURE)
        plain, shaped = len(a.call('read_state', {})), len(b.call('read_state', {}))
        self.assertLess(shaped, plain * 0.6)


junk_text = st.one_of(st.text(max_size=40), st.just(''), st.just('null'), st.just('[]'), st.just('{"accepted": true}'),
                      st.just('{"accepted": true, "data": {"rules": {}}}'), st.just('{"accepted": true, "data": {"rules": 5}}'),
                      st.just('{"accepted": false, "data": {"rules": {"conventions": 1}}}'),
                      st.just('{"accepted": true, "data": []}'))
junk_args = st.one_of(st.none(), st.integers(), st.text(max_size=5), st.lists(st.integers(), max_size=2),
                      st.dictionaries(st.text(max_size=5), st.one_of(st.none(), st.integers(), st.text(max_size=5)), max_size=3))


class ShapeReplyFuzz(unittest.TestCase):
    @SLOW
    @given(st.one_of(st.just('read_state'), st.text(max_size=8)), junk_args, junk_text)
    def test_never_raises_and_changes_nothing_it_should_not(self, tool, args, text):
        out = ws.shape_reply(tool, args, text)
        self.assertIsInstance(out, str)
        if out != text:
            self.assertEqual(tool, 'read_state')
            self.assertIn('conventions', text)
        self.assertEqual(ws.shape_reply(tool, args, out), out)       # shaping twice is shaping once

    def test_only_an_accepted_whole_view_with_conventions_is_changed(self):
        ok = json.dumps({'accepted': True, 'data': {'rules': {'conventions': {'x': 1}, 'a': 2}, 'state': {}}})
        self.assertNotEqual(ws.shape_reply('read_state', {}, ok), ok)
        self.assertNotEqual(ws.shape_reply('read_state', {'section': 'all'}, ok), ok)
        for tool, args in (('read_state', {'section': 'rules'}), ('read_state', {'section': 'state'}), ('read_state', {'x': 1}),
                           ('advance_day', {}), ('read_recovery_offers', {}), ('read_state', None)):
            self.assertEqual(ws.shape_reply(tool, args, ok), ok)
        refused = json.dumps({'accepted': False, 'data': {'rules': {'conventions': {}}}})
        self.assertEqual(ws.shape_reply('read_state', {}, refused), refused)


class SwitchAndServerAgree(unittest.TestCase):
    def test_the_arguments_for_every_switch_pair_agree_with_the_check(self):
        for ts in ('v0.7', 'v0.8'):
            for osh in ('v0.7', 'trimmed'):
                sw = {'tool_set': ts, 'output_shaping': osh}
                args = hc.world_server_args(sw, FIXTURE['fixture_id'], '/tmp/x')
                hc.check_server_args(sw, args)                                      # no error
                other = {'tool_set': ts, 'output_shaping': 'v0.7' if osh == 'trimmed' else 'trimmed'}
                with self.assertRaises(ValueError):
                    hc.check_server_args(other, args)
                other = {'tool_set': 'v0.7' if ts == 'v0.8' else 'v0.8', 'output_shaping': osh}
                with self.assertRaises(ValueError):
                    hc.check_server_args(other, args)

    def test_a_server_that_cannot_shape_cannot_be_used_for_trimmed(self):
        plain = ['-m', 'supplychainworld.world_mcp_v8', '--fixture', 'f', '--dir', 'd']
        hc.check_server_args({}, ['-m', 'supplychainworld.world_mcp_v7', '--fixture', 'f', '--dir', 'd'])
        hc.check_server_args({'tool_set': 'v0.8'}, plain)
        with self.assertRaises(ValueError):
            hc.check_server_args({'output_shaping': 'trimmed', 'tool_set': 'v0.8'}, plain)
        with self.assertRaises(ValueError):
            hc.check_server_args({}, plain)                                          # default tool_set is v0.7, server v0.8
        hc.check_server_args({}, ['some_other_script.py'])                           # not ours: not checked

    def test_the_switch_is_runnable_and_changes_the_hash(self):
        base = hc.config_hash(hc.build_config())
        trimmed = hc.config_hash(hc.build_config({'output_shaping': 'trimmed'}))
        self.assertNotEqual(base, trimmed)
        self.assertEqual(hc.build_config({'output_shaping': 'trimmed'})['switches']['output_shaping'], 'trimmed')

    def test_the_runner_refuses_a_disagreeing_server(self):
        from supplychainworld import harness_pi_runner as pr
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                pr.PiRpcSession(base_url='http://127.0.0.1:1', model_id='m', workdir=root, mcp_command=sys.executable,
                                mcp_args=hc.world_server_args({}, FIXTURE['fixture_id'], root), switches={'output_shaping': 'trimmed'})


@need_pi
class ThroughPi(unittest.TestCase):
    def test_a_whole_episode_with_trimmed_output_is_valid_and_the_model_gets_the_short_reply(self):
        from supplychainworld import harness_pi_runner as pr
        sw = {'tool_set': 'v0.8', 'output_shaping': 'trimmed'}
        steps = [hs.tool_step('mcp__world__read_state', {}), hs.tool_step('mcp__world__read_state', {'section': 'rules'})]
        steps += [hs.tool_step('mcp__world__advance_day', {'action_id': 'd%d' % i}) for i in range(5)] + [hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            with pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable,
                                 mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=sw, timeout=90,
                                 mcp_args=hc.world_server_args(sw, FIXTURE['fixture_id'], Path(root) / 'world')) as s:
                events = s.prompt('Begin.')
                record = s.run_record()
            results = tool_results(events)
            self.assertEqual(json.loads(results[0])['data']['rules']['conventions'], {'omitted': ws.OMITTED_NOTE})   # trimmed
            self.assertNotIn('statements', results[0])
            self.assertIn('statements', results[1])                          # the rules section is complete
            self.assertLess(len(results[0]), len(results[1]) + 6000)
            self.assertEqual(record['config']['switches']['output_shaping'], 'trimmed')
            ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=ep['scorecard'])
            ok, diffs = replay_v8(ep['transcript'], factory(FIXTURE))
            self.assertTrue(ok, diffs)
            self.assertTrue(r.feasible, r.codes())                           # the checker accepts the unchanged record


if __name__ == '__main__':
    unittest.main()
