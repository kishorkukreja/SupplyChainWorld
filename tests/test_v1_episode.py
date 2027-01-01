"""A whole v1 episode through real stock Pi, the manager and the independent checker, with a stand-in model (acceptance H10, end to end).

Needs Node and `npm ci --ignore-scripts` in harness/pi (skips without them; fails under SCW_REQUIRE_PI=1). The stand-in reads the decision message the
way a model would (the legal moves line), so this exercises the whole path: message, proposal, manager checks, world, log, ledger, summary.
It says nothing about model ability and nothing about how a real model will score.
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
from supplychainworld import harness_advisor as ha
from supplychainworld import harness_standin as hs
from supplychainworld import v1_episode as ep
from supplychainworld import v1_livelog as ll
from test_harness_pi_runtime import need_pi
from test_v1_adviser import FakeAsk
from test_v1_plan import CASES

LEGAL = re.compile(r'Legal moves now: ([a-z_, ]+?)\.')


def last_user_text(req):
    for m in reversed(req.get('messages') or []):
        if m.get('role') == 'user':
            c = m.get('content')
            return c if isinstance(c, str) else ''.join(p.get('text', '') for p in c if isinstance(p, dict))
    return ''


def reading_policy(req):
    """Reads the legal-moves line of the decision message. Proposes a plan when asked, passes where it can, closes the day when that is all it may do."""
    msgs = req.get('messages') or []
    if msgs and msgs[-1].get('role') == 'tool':
        return hs.text_step('done')
    m = LEGAL.search(last_user_text(req))
    moves = [x.strip() for x in m.group(1).split(',')] if m else []
    if 'plan' in moves:
        return hs.tool_step('mcp__world__propose_move', {'move': 'plan', 'text': 'watch the delay; buy only if an order would be late'})
    if 'pass' in moves:
        return hs.tool_step('mcp__world__propose_move', {'move': 'pass'})
    return hs.tool_step('mcp__world__propose_move', {'move': 'end_day'})


def episode(profile, fixture, **kw):
    out = tempfile.mkdtemp(prefix='scw-v1e-')
    with hs.StandinServer(policy=reading_policy) as srv:
        summary = ep.run_episode(fixture, profile, base_url=srv.base_url, model_id=hs.MODEL_ID, out_dir=out, **kw)
        return summary, Path(out), list(srv.requests)


@need_pi
class WholeEpisode(unittest.TestCase):
    def test_every_profile_and_case_completes_with_clean_records(self):
        for profile in ('onestep_v9', 'planned_v9', 'previewed_v9', 'skilled_v9', 'summed_v9', 'helpers_v9'):
            for fixture in CASES:
                s, out, requests = episode(profile, fixture)
                self.assertEqual(s['stats']['stop'], 'complete', (profile, fixture))
                for key in ('live_log_problems', 'ledger_problems', 'audit_problems'):
                    self.assertEqual(s[key], [], (profile, fixture, key))
                self.assertTrue(isinstance(s['grade'], dict))
                self.assertGreaterEqual(len(requests), s['stats']['turns'], (profile, fixture))   # at least one model request per turn
                self.assertTrue((out / 'v1' / 'summary.json').exists())

    def test_the_summary_reports_requests_and_input_size_per_game(self):
        s, _, requests = episode('planned_v9', 's09-warned-delayed-10d')
        st = s['stats']
        self.assertGreater(st['model_requests'], 0)
        self.assertGreater(st['prompt_chars'], 0)
        self.assertGreater(st['max_prompt_chars'], 0)
        self.assertLess(st['max_prompt_chars'], 6000)

    def test_planned_profiles_plan_on_day_1_and_onestep_does_not(self):
        s, out, _ = episode('planned_v9', 's09-sudden-5d')
        events = ll.parse((out / 'v1' / 'live_log.jsonl').read_text().splitlines())[0]
        self.assertEqual([e['day'] for e in events if e['kind'] == 'plan'][0], 1)
        s2, out2, _ = episode('onestep_v9', 's09-sudden-5d')
        self.assertFalse([e for e in ll.parse((out2 / 'v1' / 'live_log.jsonl').read_text().splitlines())[0] if e['kind'] == 'plan'])

    def test_the_advised_profile_asks_the_adviser_after_the_plan(self):
        out = tempfile.mkdtemp()
        advisor = ha.Advisor('on_request', 'glm5.3', FakeAsk(), out, fixture_id='s09-sudden-5d')
        s, out, _ = episode('advised_v9', 's09-sudden-5d', advisor=advisor)
        self.assertEqual(s['stats']['advisor_calls'], 1)

    def test_the_previewed_profile_previews_every_buy_through_real_pi(self):
        bought = set()

        def buyer(req):
            msgs = req.get('messages') or []
            if msgs and msgs[-1].get('role') == 'tool':
                return hs.text_step('done')
            text = last_user_text(req)
            m = LEGAL.search(text)
            moves = [x.strip() for x in m.group(1).split(',')] if m else []
            day = re.search(r'Day (\d+) of', text).group(1)
            if 'confirm' in moves:
                return hs.tool_step('mcp__world__propose_move', {'move': 'confirm'})
            if 'buy' in moves and day not in bought:
                bought.add(day)
                return hs.tool_step('mcp__world__propose_move', {'move': 'buy', 'choice': 'alternate', 'quantity': 2})
            return reading_policy(req)
        out = tempfile.mkdtemp(prefix='scw-v1e-')
        with hs.StandinServer(policy=buyer) as srv:
            s = ep.run_episode('s09-warned-delayed-10d', 'previewed_v9', base_url=srv.base_url, model_id=hs.MODEL_ID, out_dir=out)
        out = Path(out)
        self.assertGreaterEqual(s['stats']['previews'], 1)
        ev = ll.parse((out / 'v1' / 'live_log.jsonl').read_text().splitlines())[0]
        self.assertEqual(len([e for e in ev if e['kind'] == 'preview']), s['stats']['previews'])
        self.assertEqual(s['stats']['stop'], 'complete')

    def test_every_arm_gets_the_basic_arms_request_cap_and_the_reply_limit(self):
        from supplychainworld import harness_bare_check as bc
        from supplychainworld import harness_manager as hmg
        from supplychainworld import world_mcp_v9 as w9
        for fixture in CASES:
            self.assertEqual(ep.request_cap(fixture), bc.REQUESTS_PER_DAY * w9.fixture_by_id(fixture)['horizon_days'])
        out = tempfile.mkdtemp(prefix='scw-v1e-')
        with hs.StandinServer(policy=reading_policy) as srv:
            ep.run_episode('s09-sudden-5d', 'planned_v9', base_url=srv.base_url, model_id=hs.MODEL_ID, out_dir=out)
            limits = {r['body'].get('max_completion_tokens') or r['body'].get('max_tokens') for r in srv.requests}
        self.assertEqual(limits, {hmg.STEPWISE_MAX_TOKENS})

    def test_a_request_cap_stops_the_game_unfinished_and_plays_nothing_more(self):
        out = tempfile.mkdtemp(prefix='scw-v1e-')
        with hs.StandinServer(policy=reading_policy) as srv:
            s = ep.run_episode('s09-warned-delayed-10d', 'planned_v9', base_url=srv.base_url, model_id=hs.MODEL_ID, out_dir=out, max_requests=6)
            self.assertLessEqual(len(srv.requests), 6)
        self.assertEqual(s['stats']['stop'], 'request_cap')
        for key in ('live_log_problems', 'ledger_problems', 'audit_problems'):
            self.assertEqual(s[key], [])

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            ep.run_episode('s09-sudden-5d', 'nope', base_url='http://127.0.0.1:1/v1', model_id='x')
        with self.assertRaises(ValueError):
            ep.run_episode('s09-sudden-5d', 'advised_v9', base_url='http://127.0.0.1:1/v1', model_id='x')


if __name__ == '__main__':
    unittest.main()
