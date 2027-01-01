"""The spend limits and the fairness rules of the v1 comparison, against v1's own request pattern (real Pi, the real model shim, a stand-in model).

No Docker here (the Harbor thread's rehearsal is the container path) and no live call: the transports are stand-ins, the Sarvam ledger is a throwaway.
What is checked: all three arms get the same cap on the model's own requests and the same reply limit; the adviser is a separate role that is
counted and priced; the free route never touches the Sarvam ledger; a cap stops an arm without a crash and leaves the records valid."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import support
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_managed_episode as hme
from supplychainworld import harness_sarvam_total as sat
from support.bare_dry_run import reply
from test_harness_pi_runtime import need_pi
from test_v1_episode import reading_policy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import v1_benchmark_episode as vb  # noqa: E402

FIXTURE = 's09-warned-delayed-10d'
FREE = 'nvidia/nemotron-3-ultra-550b-a55b:free'
SARVAM = 'glm5.3-flash'


def edge(policy=reading_policy, seen=None):
    """A transport: the policy's step as a non-streamed reply (the shim turns it into the stream Pi asks for)."""
    def call(request):
        body = json.loads(request['body'])
        if seen is not None:
            seen.append(body)
        if not body.get('tools'):
            return reply(content='Advice (stand-in): compare the earliest order date with the lot arrival day before buying.', usage={'prompt_tokens': 300, 'completion_tokens': 30})
        step = policy(body)
        usage = {'prompt_tokens': max(1, len(request['body']) // 4), 'completion_tokens': 40}
        if 'tool_call' in step:
            tc = step['tool_call']
            return reply(calls=[{'id': tc.get('id') or 'c%d' % len(str(request['body'])), 'type': 'function', 'function': {'name': tc['name'], 'arguments': json.dumps(tc['arguments'])}}], usage=usage)
        return reply(content=step['text'], usage=usage)
    return call


def run(arm, model=FREE, provider='openrouter', policy=reading_policy, fixture=FIXTURE, seen=None):
    support.fresh_ledger(160.43)
    spent = sat.status()['spent_inr']
    budget = bc.RunBudget(200.0, spent) if (provider == 'sarvam' or vb.ARMS[arm]['advisor']) else None
    transports = {provider: edge(policy, seen)}
    if vb.ARMS[arm]['advisor']:
        transports['sarvam'] = edge(policy, seen)
    keys = {p: 'mock-key-held-by-python' for p in transports}
    with support.neutral_tempdir() as root, tempfile.TemporaryDirectory() as ledger:
        res = vb.run_arm_episode(arm, fixture, model, provider, transports=transports, keys=keys, workdir=root, ledger_dir=ledger, budget=budget, allowance_inr=None if budget else 1.0)
    res['ledger_spent_before'], res['ledger_spent_after'] = spent, sat.status()['spent_inr']
    return res


class TheLimitsAreTheSameForEveryArm(unittest.TestCase):
    def test_model_request_cap_is_equal_and_only_the_adviser_gets_extra_shim_room(self):
        for fixture, days in (('s09-sudden-5d', 5), (FIXTURE, 10), ('s09-multitier-cancel-10d', 10)):
            caps = {vb.model_request_cap(fixture) for _ in vb.ARMS}
            self.assertEqual(caps, {bc.REQUESTS_PER_DAY * days}, fixture)
            self.assertEqual(vb.shim_cap('basic', fixture), vb.shim_cap('onestep', fixture))
            self.assertEqual(vb.shim_cap('full', fixture) - vb.shim_cap('basic', fixture), vb.ADVISOR_ALLOWANCE)

    def test_reply_limit_is_the_benchmarks_for_every_arm(self):
        self.assertEqual(hme.OUTPUT_TOKENS, 16384)
        from supplychainworld import harness_manager as hmg
        self.assertEqual(hmg.STEPWISE_MAX_TOKENS, hme.OUTPUT_TOKENS)

    def test_a_model_the_plan_does_not_list_is_refused_before_any_request(self):
        with self.assertRaises(bc.BareCheckError):
            run('onestep', model='unlisted/model:free')

    def test_an_unknown_arm_is_refused(self):
        with self.assertRaises(bc.BareCheckError):
            vb.run_arm_episode('quick', FIXTURE, FREE, 'openrouter', transports={}, keys={}, workdir='/tmp/x', ledger_dir='/tmp/y')


@need_pi
class ThroughRealPiAndTheShim(unittest.TestCase):
    def test_all_three_arms_finish_within_the_same_model_cap_and_are_graded(self):
        for arm in ('basic', 'onestep', 'full'):
            with self.subTest(arm=arm):
                r = run(arm, policy=reading_policy if arm != 'basic' else basic_policy)
                self.assertIsNone(r['stop'], r['stop'])
                self.assertTrue(r['grade']['completed'])
                self.assertEqual(r['model_request_cap'], 60)
                model_requests = r['requests'] - r['advisor_requests']
                self.assertLessEqual(model_requests, r['model_request_cap'])
                self.assertEqual(r['grade']['hard_violation_codes'], [])

    def test_the_free_route_never_touches_the_sarvam_ledger(self):
        r = run('onestep')
        self.assertEqual(r['ledger_spent_after'], r['ledger_spent_before'])
        self.assertEqual(r['inr_this_episode'], 0.0)

    def test_the_adviser_is_a_counted_and_priced_separate_role_of_at_most_three_calls(self):
        r = run('full')
        self.assertTrue(1 <= r['advisor_requests'] <= vb.ADVISOR_ALLOWANCE, r['advisor_requests'])
        self.assertGreater(r['advisor_inr'], 0)
        self.assertGreater(r['ledger_spent_after'], r['ledger_spent_before'])
        self.assertEqual(r['manager']['stats']['advisor_calls'], r['advisor_requests'])

    def test_a_sarvam_model_in_the_one_step_arm_spends_only_within_the_run_allowance(self):
        r = run('onestep', model=SARVAM, provider='sarvam')
        self.assertIsNone(r['stop'])
        self.assertGreater(r['inr_this_episode'], 0)
        self.assertLess(r['inr_this_episode'], 200.0)
        self.assertEqual(r['advisor_requests'], 0)

    def test_the_manager_stops_at_the_cap_with_a_reason_and_valid_records(self):
        original = vb.model_request_cap
        vb.model_request_cap = lambda fixture_id: 6
        try:
            r = run('onestep')
        finally:
            vb.model_request_cap = original
        self.assertEqual(r['manager']['stats']['stop'], 'request_cap')
        self.assertLessEqual(r['requests'], 6)
        self.assertEqual(r['manager']['live_log_problems'] + r['manager']['ledger_problems'] + r['manager']['audit_problems'], [])
        self.assertIsNotNone(r['stop'])          # the game is unfinished, so it is reported as such and never scored as a finished one

    def test_the_shim_refuses_the_basic_arm_past_its_cap_and_the_episode_still_ends(self):
        def reads_forever(body):
            msgs = body.get('messages') or []
            if msgs and msgs[-1].get('role') == 'tool':
                return {'tool_call': {'name': 'mcp__world__read_state', 'arguments': {}}}
            return {'tool_call': {'name': 'mcp__world__read_state', 'arguments': {}}}
        r = run('basic', policy=reads_forever)
        self.assertLessEqual(r['requests'], vb.shim_cap('basic', FIXTURE))
        self.assertIsNotNone(r['stop'])


def basic_policy(body):
    """What a model does in the basic arm: reads, then plays the whole game with the world's own tools (no propose tool there)."""
    names = {(t.get('function') or t).get('name') for t in body.get('tools') or []}
    msgs = body.get('messages') or []
    done = sum(1 for m in msgs if m.get('role') == 'tool')
    if 'mcp__world__advance_day' not in names:
        return {'text': 'done'}
    if done >= 10:
        return {'text': 'done'}
    return {'tool_call': {'name': 'mcp__world__advance_day', 'arguments': {}}}


if __name__ == '__main__':
    unittest.main()
