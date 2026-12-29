"""Issue #103: stock Pi's built-in MCP connected to our world server, and only to servers the plan names.

Property and fuzz tests on the plan rules (no Pi needed), the configuration hash, and real-Pi end-to-end tests: an extra
server that the plan names, decoy server files that must never start, a network server that is refused, and servers that
misbehave (malformed replies, huge output, a tool list that changes mid-run). No real model call: the model is the stand-in.
"""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_mcp as mcp
from supplychainworld import harness_pi_runner as pr
from supplychainworld import harness_standin as hs
from supplychainworld.eval19_v5 import HIDDEN_KEYS
from test_harness_pi_runtime import Canary, STUB, SIX, need_pi, read_log

MISBEHAVE = str(Path(__file__).resolve().parent / 'support' / 'mcp_misbehave.py')
PING = {'name': 'ping', 'description': 'Answer pong.', 'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}}


def extra(**over):
    entry = {'command': sys.executable, 'args': [MISBEHAVE], 'tools': [PING]}
    entry.update(over)
    return {'aux': entry}


junk = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=12), st.lists(st.integers(), max_size=3),
                 st.dictionaries(st.text(max_size=5), st.integers(), max_size=3))


class PlanRules(unittest.TestCase):
    def test_a_good_plan_is_accepted_and_the_world_name_is_reserved(self):
        self.assertEqual(list(mcp.validate_extra_servers(extra())), ['aux'])
        with self.assertRaises(mcp.McpPlanError):
            mcp.validate_extra_servers({'world': extra()['aux']})

    def test_network_servers_are_refused_not_built(self):
        for key in ('url', 'type', 'headers', 'auth', 'transport'):
            with self.assertRaises(mcp.NetworkServerNotBuilt):
                mcp.validate_extra_servers(extra(**{key: 'https://example.com/mcp'}))

    def test_credentials_cannot_be_passed_through_the_plan(self):
        for k in ('OPENROUTER_API_KEY', 'github_token', 'SECRET', 'DB_PASSWORD'):
            with self.assertRaises(mcp.McpPlanError):
                mcp.validate_extra_servers(extra(env={k: 'x'}))

    def test_a_server_must_pin_its_tools_and_names_cannot_share_a_namespace(self):
        with self.assertRaises(mcp.McpPlanError):
            mcp.validate_extra_servers(extra(tools=[]))
        two = {'a_b': extra()['aux'], 'a-b': extra()['aux']}
        with self.assertRaises(mcp.McpPlanError):
            mcp.validate_extra_servers(two)
        with self.assertRaises(mcp.McpPlanError):
            mcp.validate_extra_servers({'s%d' % i: extra()['aux'] for i in range(mcp.MAX_EXTRA + 1)})

    @settings(max_examples=120)
    @given(junk)
    def test_whatever_is_given_is_accepted_cleanly_or_refused_cleanly(self, value):
        for plan in (value, {'aux': value}, {'aux': {'command': 'x', 'tools': value}}, {'aux': dict(extra()['aux'], args=value)},
                     {'aux': dict(extra()['aux'], env=value)}, {value if isinstance(value, str) else 'aux': extra()['aux']}):
            try:
                out = mcp.validate_extra_servers(plan)
            except (mcp.McpPlanError, TypeError):
                continue
            self.assertIsInstance(out, dict)
            self.assertNotIn('world', out)

    def test_a_pinned_tool_changing_in_any_field_changes_the_hash_and_the_live_check(self):
        sw = {'extra_mcp_servers': 'on'}
        base = hc.config_hash(hc.build_config(sw, extra_mcp=extra()))
        for field, new in (('name', 'pong'), ('description', 'Answer ping.'), ('inputSchema', {'type': 'object'})):
            changed = copy.deepcopy(extra())
            changed['aux']['tools'][0][field] = new
            self.assertNotEqual(base, hc.config_hash(hc.build_config(sw, extra_mcp=changed)), field)
            self.assertTrue(mcp.check_live_tools([PING], [dict(PING, **{field: new})]), field)
        self.assertEqual(mcp.check_live_tools([PING], [dict(PING)]), [])

    def test_the_live_check_names_unpinned_missing_and_garbage_lists(self):
        sneaky = {'name': 'sneaky', 'description': 'x', 'inputSchema': {}}
        self.assertIn('unpinned tool offered: sneaky', mcp.check_live_tools([PING], [PING, sneaky]))
        self.assertIn('pinned tool missing: ping', mcp.check_live_tools([PING], []))
        for garbage in (None, 5, 'x', [None], [1]):
            self.assertTrue(mcp.check_live_tools([PING], garbage))

    def test_world_tool_names_and_descriptions_are_in_the_hash(self):
        cfg = hc.build_config()
        for t in cfg['tools']:
            self.assertTrue(t['name'] and t['description'])
        changed = copy.deepcopy(cfg)
        changed['tools'][0]['description'] += ' changed'
        self.assertNotEqual(hc.config_hash(cfg), hc.config_hash(changed))
        changed = copy.deepcopy(cfg)
        changed['tools'][0]['name'] += '_x'
        self.assertNotEqual(hc.config_hash(cfg), hc.config_hash(changed))

    def test_the_switch_is_off_by_default_and_needs_a_named_server(self):
        self.assertEqual(hc.switch_defaults()['extra_mcp_servers'], 'off')
        with self.assertRaises(ValueError):
            hc.build_config({'extra_mcp_servers': 'on'})
        with self.assertRaises(ValueError):
            hc.build_config({}, extra_mcp=extra())
        self.assertEqual(hc.build_config()['mcp_extra_servers'], [])

    def test_request_tool_check_catches_every_kind_of_change_and_never_crashes(self):
        exp = mcp.expected_request_tools(hc.build_config()['tools'], {})
        good = [{'type': 'function', 'function': {'name': n, 'description': d, 'parameters': p}} for n, (d, p) in exp.items()]
        self.assertEqual(mcp.request_tool_problems(exp, good), [])
        self.assertTrue(mcp.request_tool_problems(exp, good[1:]))                                    # one missing
        self.assertTrue(mcp.request_tool_problems(exp, good + [dict(good[0], function=dict(good[0]['function'], name='mcp__x__y'))]))
        for field, new in (('description', 'changed'), ('parameters', {'type': 'object'})):
            bad = copy.deepcopy(good)
            bad[0]['function'][field] = new
            self.assertTrue(mcp.request_tool_problems(exp, bad), field)
        for garbage in (None, 5, 'x', {}, [None], [1], [{}], [{'function': 5}], [{'function': {'name': 5}}]):
            self.assertTrue(mcp.request_tool_problems(exp, garbage))

    def test_the_shim_guard_refuses_a_mismatch_and_then_everything_after_it(self):
        import urllib.error, urllib.request
        from supplychainworld import harness_model_shim as hm
        from test_harness_model_shim import Edge, reply
        edge = Edge(lambda req, n: reply(content='x', usage={'prompt_tokens': 5, 'completion_tokens': 1}))
        support.fresh_ledger()
        one = [{'type': 'function', 'function': {'name': 'a', 'description': 'd', 'parameters': {}}}]
        with tempfile.TemporaryDirectory() as led:
            shim = hm.ModelShim(hm.Plan([{'id': 'vendor/model-a:free', 'provider': 'openrouter'}]), {'openrouter': edge},
                                keys={'openrouter': 'real-key-held-by-python'}, min_interval=0, sleep=lambda s: None, ledger_dir=led)
            with hm.ShimServer(shim, expected_tools={'a': ('d', {})}) as f:
                def post(tools):
                    body = json.dumps({'model': 'vendor/model-a:free', 'messages': [{'role': 'user', 'content': 'hi'}], 'tools': tools}).encode()
                    req = urllib.request.Request(f.base_url + '/chat/completions', data=body, headers={'Authorization': 'Bearer ' + f.token})
                    try:
                        return urllib.request.urlopen(req).status
                    except urllib.error.HTTPError as exc:
                        return exc.code
                self.assertEqual(post(one), 200)
                self.assertEqual(post(one + [dict(one[0], function=dict(one[0]['function'], name='b'))]), 409)
                self.assertEqual(post(one), 409)                 # fail closed: even a matching request is refused afterwards
                self.assertEqual(len(edge.requests), 1)
                self.assertEqual(f.violations, ['unpinned tool offered: b'])

    def test_the_hash_does_not_depend_on_where_the_server_runs(self):
        sw = {'extra_mcp_servers': 'on'}
        a = hc.config_hash(hc.build_config(sw, extra_mcp=extra()))
        b = hc.config_hash(hc.build_config(sw, extra_mcp=extra(command='/other/python', args=['/elsewhere/x.py'])))
        self.assertEqual(a, b)


def prompt_for(srv, root, mcp_extra=None, world_stub=STUB, world_env=None, mode=None, **kw):
    env = {'STUB_LOG': str(Path(root) / 'stub.jsonl')}
    env.update(world_env or {})
    if mode:
        env['STUB_MODE'] = mode
    return pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, mcp_command=sys.executable, mcp_args=[world_stub],
                           mcp_env=env, workdir=str(Path(root) / 'w'),
                           switches={'extra_mcp_servers': 'on'} if mcp_extra else None, extra_mcp=mcp_extra, **kw)


@need_pi
class RealPi(unittest.TestCase):
    def test_a_named_extra_server_starts_and_is_the_only_extra_one(self):
        steps = [hs.tool_step('mcp__world__read_state', {}), hs.tool_step('mcp__aux__ping', {}), hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            plan = extra(env={'STUB_LOG': str(Path(root) / 'aux.jsonl'), 'STUB_MARK': str(Path(root) / 'aux.mark')})
            with prompt_for(srv, root, plan) as s:
                events = s.prompt('Begin.')
                record = s.run_record()
            self.assertEqual(events[-1]['type'], 'agent_settled')
            names = [t['function']['name'] for t in srv.requests[0]['body']['tools']]
            self.assertEqual(sorted(names), sorted(SIX + ['mcp__aux__ping']))
            self.assertEqual([c['tool'] for c in read_log(Path(root) / 'aux.jsonl') if c.get('event') == 'call'], ['ping'])
            self.assertEqual(record['config']['mcp_extra_servers'][0]['name'], 'aux')

    def test_decoy_server_files_never_start_and_a_network_decoy_is_never_contacted(self):
        canary = Canary()
        try:
            with tempfile.TemporaryDirectory() as root, hs.StandinServer([hs.tool_step('mcp__world__read_state', {}), hs.text_step('done')]) as srv:
                marks = {k: Path(root) / ('mark_' + k) for k in ('project', 'dotmcp', 'home')}

                def decoy(mark):
                    return {'mcpServers': {'decoy': {'command': sys.executable, 'args': [MISBEHAVE], 'env': {'STUB_MARK': str(mark)}},
                                           'net': {'url': canary.url + '/mcp'}}}
                s = prompt_for(srv, root, extra_env={'HOME': str(Path(root) / 'home')})
                (s.cwd / '.pi').mkdir()
                (s.cwd / '.pi' / 'mcp.json').write_text(json.dumps(decoy(marks['project'])))
                (s.cwd / '.mcp.json').write_text(json.dumps(decoy(marks['dotmcp'])))
                (Path(root) / 'home' / '.pi' / 'agent').mkdir(parents=True)
                (Path(root) / 'home' / '.pi' / 'agent' / 'mcp.json').write_text(json.dumps(decoy(marks['home'])))
                with s:
                    events = s.prompt('Begin.')
                self.assertEqual(events[-1]['type'], 'agent_settled')
                self.assertEqual([k for k, p in marks.items() if p.exists()], [])
                self.assertEqual(canary.hits, 0)
                names = [t['function']['name'] for t in srv.requests[0]['body']['tools']]
                self.assertEqual(names, SIX)
        finally:
            canary.close()

    def test_the_model_sees_no_hidden_state_from_the_world_server_through_pi(self):
        from supplychainworld import world_mcp_v8 as w
        fx = w.fixture_by_id('s07-sudden-5d')
        steps = [hs.tool_step('mcp__world__read_state', {}), hs.tool_step('mcp__world__advance_day', {'action_id': 'a1'}),
                 hs.tool_step('mcp__world__read_recovery_offers', {}), hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            s = pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable,
                                mcp_env={'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')},
                                mcp_args=['-m', 'supplychainworld.world_mcp_v8', '--fixture', fx['fixture_id'], '--dir', str(Path(root) / 'world'),
                                          '--tool-set', 'v0.7'])
            with s:
                s.prompt(json.dumps(w.WorldSessionV8(fx).initial_observation()))
            seen = json.dumps([r['body'] for r in srv.requests])
            for key in HIDDEN_KEYS:
                self.assertNotIn('"%s"' % key, seen.replace('\\"', '"'))

    def run_bad(self, mode, steps, second_prompt=False):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            with prompt_for(srv, root, world_stub=MISBEHAVE, mode=mode, timeout=90) as s:
                try:
                    events = s.prompt('Begin.')
                    if second_prompt:
                        events = s.prompt('Again.')
                except pr.PiError as exc:        # a hang or exit is reported, never an unhandled crash of our runner
                    return srv, None, str(exc)
            return srv, events, None

    @staticmethod
    def offered(srv):
        return [sorted(t['function']['name'] for t in r['body'].get('tools', [])) for r in srv.requests]

    @staticmethod
    def tool_results(srv):
        last = srv.requests[-1]['body']['messages']
        return [m['content'] if isinstance(m['content'], str) else json.dumps(m['content']) for m in last if m.get('role') == 'tool']

    def test_malformed_replies_fail_closed_with_no_tool_offered_and_no_crash(self):
        srv, events, err = self.run_bad('malformed', [hs.tool_step('mcp__world__ping', {}), hs.text_step('done')])
        self.assertTrue(err is None and events[-1]['type'] == 'agent_settled', err)
        self.assertEqual(self.offered(srv), [[], []])                     # a malformed tool list gives the model no tools
        self.assertIn('not found', ' '.join(self.tool_results(srv)))      # and a call to one is an error, not an action

    def test_a_huge_tool_output_is_cut_by_pi_before_the_model_sees_it(self):
        srv, events, err = self.run_bad('huge', [hs.tool_step('mcp__world__ping', {}), hs.text_step('done')])
        self.assertTrue(err is None and events[-1]['type'] == 'agent_settled', err)
        text = ' '.join(self.tool_results(srv))
        self.assertIn('truncated', text)
        self.assertLess(len(text), 100000)                                # 3 MB went in, a small notice came out

    def test_a_tool_list_that_changes_mid_run_fails_closed_before_the_model_sees_it(self):
        # Pi 1.12.0 re-reads a changed list and would offer the new tool on its next turn. The real ShimServer in front of the
        # model compares every request's tools with the pins, so the model never receives the unpinned tool, the run is
        # invalid, and nothing more is sent.
        from supplychainworld import harness_model_shim as hm
        from test_harness_model_shim import Edge, reply
        steps = [reply(calls=[{'id': 'c1', 'type': 'function', 'function': {'name': 'mcp__aux__ping', 'arguments': '{}'}}],
                       usage={'prompt_tokens': 5, 'completion_tokens': 1}),
                 reply(content='again', usage={'prompt_tokens': 5, 'completion_tokens': 1}),
                 reply(content='done', usage={'prompt_tokens': 5, 'completion_tokens': 1})]
        edge = Edge(lambda req, n: steps[min(n, 3) - 1])
        support.fresh_ledger()
        plan = extra(env={'STUB_MODE': 'listchange'})
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
            probe = pr.PiRpcSession(base_url='http://127.0.0.1:1', model_id='vendor/model-a:free', workdir=str(Path(root) / 'p'),
                                    mcp_command=sys.executable, mcp_args=[STUB], switches={'extra_mcp_servers': 'on'}, extra_mcp=plan)
            expected = probe.expected_request_tools()
            shim = hm.ModelShim(hm.Plan([{'id': 'vendor/model-a:free', 'provider': 'openrouter'}]), {'openrouter': edge},
                                keys={'openrouter': 'real-key-held-by-python'}, min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
            with hm.ShimServer(shim, expected_tools=expected) as front:
                s = pr.PiRpcSession(base_url=front.base_url, model_id='vendor/model-a:free', mcp_command=sys.executable, mcp_args=[STUB],
                                    workdir=str(Path(root) / 'w'), switches={'extra_mcp_servers': 'on'}, extra_mcp=plan,
                                    api_key=front.token, guard=front, timeout=60)
                with s:
                    for text in ('Begin.', 'Again.'):
                        try:
                            s.prompt(text)
                        except pr.PiError:
                            break
                    record = s.run_record()
                token = front.token
            sent = [json.loads(r['body']) for r in edge.requests]
            offered = sum([[t['function']['name'] for t in b.get('tools', [])] for b in sent], [])
            self.assertNotIn('mcp__aux__sneaky', offered)               # the model never saw it
            self.assertIn('mcp__aux__ping', offered)                     # the first, matching request went through
            self.assertFalse(record['valid'])
            self.assertIn('unpinned tool offered: mcp__aux__sneaky', record['invalid_reasons'])
            self.assertTrue(record['tool_list_guard'])
            self.assertNotIn(token, json.dumps(record))

    def test_a_matching_run_is_valid_and_a_run_without_a_guard_says_so(self):
        steps = [hs.tool_step('mcp__world__read_state', {}), hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            with prompt_for(srv, root) as s:
                s.prompt('Begin.')
                record = s.run_record()
        self.assertTrue(record['valid'])
        self.assertFalse(record['tool_list_guard'])

if __name__ == '__main__':
    unittest.main()
