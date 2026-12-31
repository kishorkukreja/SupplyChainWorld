"""The profiles on the S01 v0.9 world (pi_bare_v9, full_v1_v9): server args, the hooks server on v0.9, the grader, a whole episode.

Traceability:
  a v9 profile asks for a v9 server that Pi's own checks accept, and a v7/v8 server for a v9 switch is refused ..... Profiles
  the hooks server on v0.9 keeps every v0.8 behaviour and writes a record the v0.9 checker accepts ................ HooksOnV9
  grade_episode reads all three transcript schemas and rejects a tampered v0.9 record ............................ Grader
  full_v1_v9 and pi_bare_v9 complete a whole s09 episode through real Pi, feasible, replayable, leak-free ....... ThroughPi
"""
import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from hypothesis import given, settings, strategies as st

import sys

import support  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from supplychainworld import episode_grade as eg
from supplychainworld import harness_config as hc
from supplychainworld import harness_profiles as hprof
from supplychainworld import world_mcp_hooked as hooked
from supplychainworld import world_mcp_hooked_v9 as hv9
from supplychainworld import world_mcp_v9 as w9

from test_harness_pi_runtime import need_pi
import bare_dry_run as dry  # noqa: E402
from test_world_mcp_v9 import plain, keys_anywhere

FIXTURE = w9.fixture_by_id('s09-sudden-5d')


class Profiles(unittest.TestCase):
    def test_the_v9_profiles_are_distinct_valid_and_ask_for_v9_servers(self):
        hashes = {hprof.config_hash_for(n) for n in hprof.names()}
        self.assertEqual(len(hashes), len(hprof.names()))
        for n, module in (('pi_bare_v9', hc.V9_SERVER_MODULE), ('full_v1_v9', hc.HOOKED_V9_SERVER_MODULE)):
            args = hprof.world_server_args(n, 's09-sudden-5d', '/x')
            self.assertEqual(args[:2], ['-m', module])
            _, base = hprof.stage4_for(n)
            hc.check_server_args(base, args)
            hc.check_checked_server_args(base, args)
            self.assertEqual(base['tool_set'], 'v0.9')
        self.assertEqual(hprof.config_hash_for('pi_bare'), hc.config_hash(hc.build_config({})))        # nothing recorded changes

    def test_a_server_of_the_wrong_version_for_the_switch_is_refused(self):
        _, base = hprof.stage4_for('full_v1_v9')
        _, base8 = hprof.stage4_for('full_v1')
        with self.assertRaises(ValueError):
            hc.check_checked_server_args(base, hprof.world_server_args('full_v1', 's07-sudden-5d', '/x'))
        with self.assertRaises(ValueError):
            hc.check_checked_server_args(base8, hprof.world_server_args('full_v1_v9', 's09-sudden-5d', '/x'))
        with self.assertRaises(ValueError):
            hc.check_server_args(hprof.stage4_for('pi_bare_v9')[1], hprof.world_server_args('pi_bare', 's07-sudden-5d', '/x'))

    def test_the_prompt_and_tool_text_for_v9_name_days(self):
        prompt, tools = hc.load_bare_inputs('v0.9')
        self.assertIn('days', prompt)
        adv = [t for t in tools if t['name'] == 'advance_day'][0]
        self.assertIn('days', adv['inputSchema']['properties'])


class HooksOnV9(unittest.TestCase):
    def make(self, d, **kw):
        sw = dict(hooks_before=True, hooks_after=True, hooks_day_end=True, hooks_error=True, domain_tools=True)
        sw.update(kw)
        return hv9.HookedWorldSessionV9(FIXTURE, d, **sw)

    @settings(max_examples=30, deadline=None)
    @given(st.lists(plain, min_size=1, max_size=30))
    def test_any_sequence_through_the_hooks_server_gives_a_valid_record_and_no_leak(self, seq):
        with tempfile.TemporaryDirectory() as d:
            s = self.make(d)
            replies = [json.loads(s.call(t, a)) for t, a in [('read_state', {})] + seq]     # a blocked call is never sent, so start with one the world records
            g = eg.grade_episode(FIXTURE['fixture_id'], Path(d) / w9.EPISODE)
            self.assertTrue(g['verifier_feasible'], g['violations'])
            self.assertTrue(g['replay_reproduced'] or not g['completed'] and g['replay_differences'] == ['status'], g['replay_differences'])
            from supplychainworld.eval19_v5 import HIDDEN_KEYS
            self.assertFalse(set(keys_anywhere(replies)) & set(HIDDEN_KEYS))

    def test_days_goes_through_the_hooks_and_a_restart_rebuilds_the_same_record(self):
        with tempfile.TemporaryDirectory() as d:
            s = self.make(d)
            s.call('advance_day', {'days': 2, 'action_id': 'k1'})
            before = s.episode()
            again = self.make(d)
            self.assertEqual(again.episode(), before)

    def test_the_tool_list_has_days_and_the_calculators(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d:
            s = self.make(d)
            real = hooked.v8.load_tools
            hooked.v8.load_tools = lambda _t: w9.load_tools()
            try:
                hooked.serve(s, 'v0.9', io.StringIO(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}) + '\n'), out)
            finally:
                hooked.v8.load_tools = real
        tools = json.loads(out.getvalue())['result']['tools']
        names = {t['name'] for t in tools}
        self.assertIn('advance_day', names)
        self.assertGreater(len(names), 5)         # the tools plus calculators
        self.assertIn('days', [t for t in tools if t['name'] == 'advance_day'][0]['inputSchema']['properties'])


class Grader(unittest.TestCase):
    def test_a_tampered_v9_record_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            s = w9.WorldSessionV9(FIXTURE, d)
            for _ in range(FIXTURE['horizon_days'] + 1):
                s.call('advance_day', {})
            path = Path(d) / w9.EPISODE
            good = eg.grade_episode(FIXTURE['fixture_id'], path)
            self.assertTrue(good['completed'] and good['verifier_feasible'] and good['replay_reproduced'])
            ep = json.loads(path.read_text())
            bad = deepcopy(ep)
            bad['scorecard']['cost']['net_cost'] += 1
            path.write_text(json.dumps(bad))
            self.assertFalse(eg.grade_episode(FIXTURE['fixture_id'], path)['verifier_feasible'])

    def test_older_schemas_still_grade(self):
        from supplychainworld import world_mcp_v7 as w7
        from supplychainworld import world_mcp_v8 as w8
        for cls in (w7.WorldSession, w8.WorldSessionV8):
            f = w7.fixture_by_id('s07-sudden-5d')
            with tempfile.TemporaryDirectory() as d:
                s = cls(f, d)
                for _ in range(f['horizon_days'] + 1):
                    s.call('advance_day', {})
                g = eg.grade_episode('s07-sudden-5d', Path(d) / w7.EPISODE)
                self.assertTrue(g['completed'] and g['verifier_feasible'] and g['replay_reproduced'], g)


def run_profile_v9(profile, scripted=None):
    """The agent side through a real ModelShim on a mock edge, then the grader, as a host would do it."""
    from supplychainworld import harness_managed_episode as hme
    from supplychainworld import harness_model_shim as hm
    from test_harness_pilot import scripted_edge
    seen, count, edge_state = [], [0], scripted or scripted_edge()

    def edge(request):
        seen.append(request['body'])
        count[0] += 1
        return edge_state(request, count[0])
    support.fresh_ledger(160.43)
    sys_path = str(Path(__file__).resolve().parents[1] / 'scripts')
    import sys
    sys.path.insert(0, sys_path)
    import harness_bare_episode as be
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
        plan = hm.Plan([{'id': 'nvidia/nemotron-3-ultra-550b-a55b:free', 'provider': 'openrouter'}], cap_inr=1.0, max_requests=200, max_output_tokens=4096)
        shim = hm.ModelShim(plan, {'openrouter': edge}, keys={'openrouter': 'mock-key-held-by-python'}, min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
        world_dir = Path(root) / 'world'
        try:
            with hm.ShimServer(shim) as srv:
                summary, stop = hme.run_agent(profile, FIXTURE['fixture_id'], be.first_prompt(FIXTURE), w9.WorldSessionV9(FIXTURE).initial_observation(),
                                              base_url=srv.base_url, token=srv.token, model_id='nvidia/nemotron-3-ultra-550b-a55b:free',
                                              workdir=root, world_dir=world_dir, max_decisions=120)
        finally:
            shim.close()
        g = eg.grade_episode(FIXTURE['fixture_id'], world_dir / w9.EPISODE) if (world_dir / w9.EPISODE).exists() else None
        g and g['observation_leaks'].extend(be.scan_requests(FIXTURE, seen))
    return summary, stop, g, seen


@need_pi
class ThroughPi(unittest.TestCase):
    def test_full_v1_v9_and_pi_bare_v9_complete_a_whole_episode(self):
        edge = dry.scripted_edge(dry.scripted_calls(FIXTURE))
        for profile, scripted in (('full_v1_v9', None), ('pi_bare_v9', lambda req, n: edge(req))):
            summary, stop, g, _ = run_profile_v9(profile, scripted)
            self.assertIsNone(stop, stop)
            self.assertTrue(g['completed'] and g['verifier_feasible'] and g['replay_reproduced'], g)
            self.assertEqual(g['observation_leaks'], [])
            self.assertEqual(g['schema'], 'dyn09-transcript-9')


if __name__ == '__main__':
    unittest.main()
