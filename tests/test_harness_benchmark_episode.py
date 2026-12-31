"""Issue #150: one benchmark episode for each profile on the v0.9 world, through real stock Pi, the real shim and the independent checker and replay,
with a scripted stand-in model at the network edge. No model call, no key, no network. Says nothing about model ability.

Pinned: the profile names and request caps follow the world; the time limit default is the plan's 1,200 s; the folder-name guard refuses before any request.
Rehearsal: both profiles finish an episode, the record is feasible, replays exactly and leaks nothing, and the full profile's first message equals plain Pi's.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
import harness_benchmark_episode as bee  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import world_mcp_v9 as w9  # noqa: E402
from test_harness_model_shim import reply  # noqa: E402
from test_harness_pi_runtime import need_pi  # noqa: E402

FIXTURE = 's09-sudden-5d'
MODEL, PROVIDER = 'nvidia/nemotron-3-ultra-550b-a55b:free', 'openrouter'


def advancing_edge(horizon):
    """A mock model that advances the day when asked (the full profile's manager asks per decision; plain Pi is just told to act) and otherwise says done."""
    state = {'n': 0, 'advanced': 0}

    def edge(req):
        state['n'] += 1
        usage = {'prompt_tokens': 5, 'completion_tokens': 1}
        body = json.loads(req['body'])
        last = body['messages'][-1]
        text = last['content'] if isinstance(last['content'], str) else ''.join(c.get('text', '') for c in last['content'])
        if last['role'] == 'user' and text.startswith('Before the first action'):
            return reply(content='Watch the supplier and protect the key order.', usage=usage)
        want = last['role'] == 'tool' or text.startswith('Decision') or text.startswith('The plant is open')
        if want and state['advanced'] < horizon:
            state['advanced'] += 1
            return reply(calls=[{'id': 'a%d' % state['n'], 'type': 'function', 'function': {'name': 'mcp__world__advance_day', 'arguments': '{}'}}], usage=usage)
        return reply(content='done', usage=usage)
    return edge


class Pinned(unittest.TestCase):
    def test_profile_names_follow_the_world(self):
        self.assertEqual((bee.profile_name('pi_bare', 'v0.9'), bee.profile_name('full_v1', 'v0.9')), ('pi_bare_v9', 'full_v1_v9'))
        self.assertEqual((bee.profile_name('pi_bare', 'v0.7'), bee.profile_name('full_v1', 'v0.7')), ('pi_bare', 'full_v1'))
        for bad in (('nope', 'v0.9'), ('pi_bare', 'v0.1'), ('pi_bare_v9', 'v0.9')):
            with self.assertRaises(bc.BareCheckError):
                bee.profile_name(*bad)

    def test_the_two_profiles_differ_in_config_and_the_hashes_are_stable(self):
        a, b = bee.profile_config_hash('pi_bare', 'v0.9'), bee.profile_config_hash('full_v1', 'v0.9')
        self.assertNotEqual(a, b)
        self.assertEqual(a, bee.profile_config_hash('pi_bare', 'v0.9'))
        self.assertEqual(len(a), 64)

    def test_the_request_cap_is_the_plans_and_the_full_profile_gets_more_than_plain_pi(self):
        ids = [f['fixture_id'] for f in w9.load_fixtures_v9()]
        for f in ids:
            plain, full = bee.request_cap('pi_bare', f, 'v0.9', ids), bee.request_cap('full_v1', f, 'v0.9', ids)
            self.assertEqual(plain, bc.REQUESTS_PER_DAY * w9.fixture_by_id(f)['horizon_days'])
            self.assertGreater(full, plain)

    def test_the_default_time_limit_is_the_plans_1200_seconds(self):
        import inspect
        self.assertEqual(inspect.signature(bee.run_profile_episode).parameters['pi_timeout'].default, 1200)
        self.assertEqual(hb.EPISODE_TIMEOUT_S, 1200)

    def test_a_folder_that_names_the_fixture_or_a_model_is_refused_before_any_request(self):
        calls = []
        for name in (FIXTURE, 'nvidia', 'oracle'):
            with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
                bad = Path(root) / name
                bad.mkdir()
                with self.assertRaises(bc.BareCheckError):
                    bee.run_profile_episode('pi_bare', FIXTURE, MODEL, PROVIDER, transports={PROVIDER: lambda r: calls.append(r)}, keys={PROVIDER: 'k'},
                                            workdir=bad, ledger_dir=ledger)
        self.assertEqual(calls, [])

    def test_a_model_outside_the_committed_roster_is_refused(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
            with self.assertRaises(bc.BareCheckError):
                bee.run_profile_episode('pi_bare', FIXTURE, 'some/other-model:free', PROVIDER, transports={PROVIDER: lambda r: None}, keys={PROVIDER: 'k'},
                                        workdir=root, ledger_dir=ledger)


@need_pi
class ThroughPi(unittest.TestCase):
    def episode(self, profile):
        support.fresh_ledger(160.43)
        seen = []
        inner = advancing_edge(w9.fixture_by_id(FIXTURE)['horizon_days'])

        def edge(req):
            seen.append(req)
            return inner(req)
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
            res = bee.run_profile_episode(profile, FIXTURE, MODEL, PROVIDER, world='v0.9', fixtures=[FIXTURE], transports={PROVIDER: edge},
                                          keys={PROVIDER: 'mock-key-held-by-python'}, workdir=root, ledger_dir=ledger, allowance_inr=1.0)
        return res, seen

    def test_both_profiles_finish_on_v09_feasible_replayable_and_leak_free(self):
        for profile in hb.PROFILE_ORDER:
            with self.subTest(profile=profile):
                res, seen = self.episode(profile)
                g = res['grade']
                self.assertIsNone(res['stop'], res['stop'])
                self.assertTrue(g['completed'])
                self.assertTrue(g['verifier_feasible'], g['hard_violation_codes'])
                self.assertTrue(g['replay_reproduced'], g['replay_differences'])
                self.assertEqual(g['observation_leaks'], [])
                self.assertEqual(res['arm'], profile)
                self.assertEqual(len(res['request_bytes']), res['requests'])
                self.assertIsNotNone(g['metrics'])
                if profile == hb.BASELINE:
                    self.assertIsNone(res['manager'])
                else:
                    self.assertEqual(res['manager']['stop'], 'complete')

    def test_the_full_profiles_first_message_is_plain_pis(self):
        firsts = {}
        for profile in hb.PROFILE_ORDER:
            res, seen = self.episode(profile)
            first = json.loads(seen[0]['body'])['messages'][1]['content']
            firsts[profile] = first if isinstance(first, str) else ''.join(c.get('text', '') for c in first)
        self.assertTrue(firsts[hb.BASELINE].startswith('The plant is open. First observation:'))
        self.assertEqual(firsts[hb.BASELINE], firsts[hb.CANDIDATE])


if __name__ == '__main__':
    unittest.main()
