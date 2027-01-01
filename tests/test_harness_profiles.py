"""Tests for the named profiles and the agent side of an episode (issue #60). Mocked model at the network edge only; real Pi, real world server, real checker.

Traceability:
  pi_bare has the configuration hash of every earlier bare run, so no committed run plan changes ........... Profiles
  every profile builds, uses only built switches, and a bad name is refused ................................ Profiles, Fuzz
  the world server a profile asks for is one Pi accepts for that profile's switches .......................... Profiles
  full_v1 completes a whole S01 episode through real Pi, feasible, replayable and leak-free ................ ThroughPi
  pi_bare through the same code path is the plain Pi episode ................................................ ThroughPi
  a prompt the manager sends is scanned, and the summary holds counts and hashes only ...................... ThroughPi
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import harness_bare_episode as be  # noqa: E402
from supplychainworld import harness_config as hc  # noqa: E402
from supplychainworld import harness_managed_episode as hme  # noqa: E402
from supplychainworld import harness_model_shim as hm  # noqa: E402
from supplychainworld import harness_profiles as hprof  # noqa: E402
from supplychainworld import world_mcp_v7 as w  # noqa: E402

from test_harness_model_shim import reply  # noqa: E402
from test_harness_pi_runtime import need_pi  # noqa: E402
from test_harness_pilot import scripted_edge  # noqa: E402
import bare_dry_run as dry  # noqa: E402


class Profiles(unittest.TestCase):
    def test_pi_bare_has_the_configuration_hash_every_earlier_bare_run_has(self):
        self.assertEqual(hprof.config_hash_for('pi_bare'), hc.config_hash(hc.build_config({})))
        self.assertEqual(set(hprof.switches_for('pi_bare').items()), set(hc.switch_defaults().items()))

    def test_full_v1_is_distinct_valid_and_uses_only_built_switches(self):
        self.assertNotEqual(hprof.config_hash_for('full_v1'), hprof.config_hash_for('pi_bare'))
        sw = hprof.switches_for('full_v1')
        for name, setting in sw.items():
            default, _ = hc.SWITCHES[name]
            if setting != default and name not in ('manager', 'plan', 'skills'):
                self.assertIn((name, setting), hc.BUILT, '%s=%s is not built' % (name, setting))
        self.assertEqual((sw['manager'], sw['plan'], sw['skills']), ('on', 'start_only', 'on'))
        self.assertEqual(hprof.DEFAULT_PROFILE, 'full_v1')
        self.assertEqual(hprof.BASELINE_PROFILE, 'pi_bare')

    def test_the_description_names_the_hash_and_every_switch(self):
        for name in hprof.names():
            d = hprof.describe(name)
            self.assertEqual(d['config_sha256'], hprof.config_hash_for(name))
            self.assertEqual(set(d['switches']), set(hc.SWITCHES) | (set(d['switches']) & {'stepwise'}))       # stepwise is a stage 4 switch (harness_manager) and is named only by a profile that turns it on

    def test_the_world_server_matches_the_profile(self):
        self.assertEqual(hprof.world_server_args('pi_bare', 's07-sudden-5d', '/x')[:2], ['-m', 'supplychainworld.world_mcp_v7'])
        args = hprof.world_server_args('full_v1', 's07-sudden-5d', '/x')
        self.assertEqual(args[:2], ['-m', hc.HOOKED_SERVER_MODULE])
        _, base = hprof.stage4_for('full_v1')
        hc.check_checked_server_args(base, args)            # the same check Pi's session applies

    @settings(max_examples=40)
    @given(st.text(max_size=30))
    def test_an_unknown_profile_name_is_refused_by_every_function(self, name):
        if name in hprof.PROFILES:
            return
        for fn in (hprof.switches_for, hprof.config_for, hprof.config_hash_for, hprof.describe, hprof.stage4_for, hprof.decisions_path_for):
            with self.assertRaises(hprof.UnknownProfile):
                fn(name)


def grade(fixture, episode_path, bodies):
    """The independent checker on the world's own record, for either transcript schema (v0.7 plain server, v0.8 checked or hooks server)."""
    from supplychainworld.agent_runner_v7 import replay_v7
    from supplychainworld.agent_runner_v8 import TRANSCRIPT_SCHEMA_V8, replay_v8
    from supplychainworld.dynamic_demo_v7 import factory
    from supplychainworld.dynamic_verifier_v7 import check_observations_for_leaks, verify_run
    ep = json.loads(Path(episode_path).read_text())
    t = ep['transcript']
    report = verify_run(fixture['scenario'], ep['history'], t, horizon_days=fixture['horizon_days'],
                        scorecard=ep['scorecard'] if t['status'] == 'complete' else None)
    replay = replay_v8 if t['schema'] == TRANSCRIPT_SCHEMA_V8 else replay_v7
    ok, _ = replay(t, factory(fixture))
    leaks = list(check_observations_for_leaks(fixture['scenario'], ep['views'])) if 'views' in ep else []
    return {'completed': t['status'] == 'complete', 'verifier_feasible': report.feasible, 'replay_reproduced': ok,
            'observation_leaks': leaks + be.scan_requests(fixture, bodies), 'schema': t['schema']}


def run_profile(profile, fixture_id='s07-sudden-5d', scripted=None):
    """The agent side through a real ModelShim on a mock edge, then the checker, as a host would do it."""
    fixture = w.fixture_by_id(fixture_id)
    seen = []
    edge_state = scripted or scripted_edge()
    count = [0]

    def edge(request):
        seen.append(request['body'])
        count[0] += 1
        return edge_state(request, count[0])
    support.fresh_ledger(160.43)
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
        plan = hm.Plan([{'id': 'nvidia/nemotron-3-ultra-550b-a55b:free', 'provider': 'openrouter'}], cap_inr=1.0, max_requests=200, max_output_tokens=4096)
        shim = hm.ModelShim(plan, {'openrouter': edge}, keys={'openrouter': 'mock-key-held-by-python'}, min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
        world_dir = Path(root) / 'world'
        try:
            with hm.ShimServer(shim) as srv:
                summary, stop = hme.run_agent(profile, fixture_id, be.first_prompt(fixture), w.WorldSession(fixture).initial_observation(),
                                              base_url=srv.base_url, token=srv.token, model_id='nvidia/nemotron-3-ultra-550b-a55b:free',
                                              workdir=root, world_dir=world_dir, max_decisions=120)
        finally:
            shim.close()
        graded = grade(fixture, world_dir / w.EPISODE, seen) if (world_dir / w.EPISODE).exists() else None
    return summary, stop, graded, seen


@need_pi
class ThroughPi(unittest.TestCase):
    def test_full_v1_completes_a_whole_episode_feasible_replayable_and_leak_free(self):
        summary, stop, g, seen = run_profile('full_v1')
        self.assertIsNone(stop, stop)
        self.assertTrue(g['completed'])
        self.assertTrue(g['verifier_feasible'])
        self.assertTrue(g['replay_reproduced'])
        self.assertEqual(g['observation_leaks'], [])
        self.assertEqual(summary['stop'], 'complete')
        self.assertNotIn('text', json.dumps(summary))                   # counts and hashes only

    def test_full_v1_sends_the_plan_the_skills_and_decision_prompts(self):
        _, _, _, seen = run_profile('full_v1')
        text = ' '.join(b.decode() if isinstance(b, bytes) else b for b in seen)
        self.assertIn('Notes on method', text)
        self.assertIn('Your plan (written on day 1)', text)

    def test_pi_bare_through_the_same_code_is_the_plain_pi_episode(self):
        fixture = w.fixture_by_id('s07-sudden-5d')
        edge = dry.scripted_edge(dry.scripted_calls(fixture))
        summary, stop, g, seen = run_profile('pi_bare', scripted=lambda req, n: edge(req))
        self.assertIsNone(summary)
        self.assertIsNone(stop, stop)
        self.assertTrue(g['completed'] and g['verifier_feasible'] and g['replay_reproduced'])


if __name__ == '__main__':
    unittest.main()
