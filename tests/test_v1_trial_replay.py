"""Replays of what went wrong in trial 7a0e4844590b (the first time a real model played v1), so the stand-ins show it too.

1. The model wrote a `reason` longer than the tool schema allowed. Pi refused each call before it reached the manager, the model retried the same text, and each
   retry was a model request: the turn's request cap was spent on schema errors, three turns in a row meant the fallback, and a 10-day game reached day 3 after 63
   requests. Now free text is cut in code, never refused, and the tool schema carries no length or range limit that Pi could enforce first.
2. The adviser's model was not on the live transport's list, so every ask was refused (403, not sent) and none was answered, yet the shim counted the attempts.
   Now the full arm lets the transport pass its own adviser model, and nothing else.
3. The count check added the adviser's attempts twice (they are already among the requests the transport saw).

Property and fuzz: a proposal never fails for the length of its free text; the tool schema never holds a keyword Pi checks before the manager does. End to end: whole
games through real Pi with a stand-in that always writes an over-long reason, and the advisor's asks through a real HTTP transport."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_advisor as ha
from supplychainworld import harness_standin as hs
from supplychainworld import harness_live_transport as lt
from supplychainworld import v1_analysis as va
from supplychainworld import v1_episode as ep
from supplychainworld import v1_moves as mv
from supplychainworld import v1_plan as vp
from supplychainworld import world_mcp_proposer as wp
from test_harness_pi_runtime import need_pi
from test_v1_adviser import FakeAsk
from test_v1_episode import LEGAL, last_user_text
from test_v1_plan import CASES

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests' / 'support'))
SLOW = settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck), derandomize=True)
PI_CHECKED = {'maxLength', 'minLength', 'minimum', 'maximum', 'pattern', 'maxItems', 'minItems', 'exclusiveMinimum', 'exclusiveMaximum', 'multipleOf', 'format'}


def keywords(schema):
    found = set()
    if isinstance(schema, dict):
        found |= set(schema) & PI_CHECKED
        for v in schema.values():
            found |= keywords(v)
    elif isinstance(schema, list):
        for v in schema:
            found |= keywords(v)
    return found


class FreeTextIsNeverARefusal(unittest.TestCase):
    @SLOW
    @given(st.text(max_size=3000), st.sampled_from(['pass', 'end_day', 'confirm']))
    def test_a_move_never_fails_for_the_length_of_its_reason(self, reason, kind):
        p = mv.parse_proposal({'move': kind, 'reason': reason})
        self.assertIsInstance(p, mv.Proposal)
        self.assertLessEqual(len(p.reason), mv.MAX_REASON_CHARS)

    @SLOW
    @given(st.text(min_size=1, max_size=5000).filter(lambda s: s.strip()))
    def test_a_plan_never_fails_for_its_length_and_stays_within_its_limits(self, text):
        p = mv.parse_proposal({'move': 'plan', 'text': text})
        self.assertIsInstance(p, mv.Proposal)
        self.assertLessEqual(len(p.move.text.split()), mv.PLAN_MAX_WORDS)
        self.assertLessEqual(len(p.move.text), mv.PLAN_MAX_CHARS)

    def test_the_real_reason_from_the_trial_is_accepted(self):
        reason = ('Even if primary slips to day 4, O1 ships on time: 4 on hand + 8 primary, 4/day capacity, 12 done by day-4 close. Penalty is only $18/day at 12 short, '
                  '$6/day at 4 short, cap $240. A $12-16 hedge saves less than it costs in every slip scenario; wait for a firm notice.')
        self.assertGreater(len(reason), 200)
        p = mv.parse_proposal({'move': 'pass', 'reason': reason})
        self.assertIsInstance(p, mv.Proposal)
        self.assertEqual(p.reason, reason[:200])

    def test_the_tool_schema_holds_nothing_pi_would_check_before_the_manager(self):
        self.assertEqual(keywords(wp.PROPOSE_SCHEMA), set())

    def test_what_the_code_refuses_is_still_refused(self):
        for bad in ({'move': 'buy', 'choice': 'expedite', 'quantity': 0}, {'move': 'buy', 'choice': 'expedite', 'quantity': 10 ** 9},
                    {'move': 'buy', 'choice': 'expedite', 'quantity': 2.5}, {'move': 'nope'}, {'move': 'pass', 'reason': 5}):
            self.assertIsInstance(mv.parse_proposal(bad), mv.BadProposal, bad)


LONG = 'Even if the primary slips a day, the key order still ships on time, so waiting costs less than a hedge. ' * 6


def wordy_policy(req):
    """Reads the legal moves like a model would and always writes a reason far over 200 characters."""
    msgs = req.get('messages') or []
    if msgs and msgs[-1].get('role') == 'tool':
        return hs.text_step('done')
    m = LEGAL.search(last_user_text(req))
    moves = [x.strip() for x in m.group(1).split(',')] if m else []
    if 'plan' in moves:
        return hs.tool_step('mcp__world__propose_move', {'move': 'plan', 'text': 'watch the delay, buy only if late ' * 40, 'reason': LONG})
    if 'pass' in moves:
        return hs.tool_step('mcp__world__propose_move', {'move': 'pass', 'reason': LONG})
    return hs.tool_step('mcp__world__propose_move', {'move': 'end_day', 'reason': LONG})


@need_pi
class WordyModelThroughPi(unittest.TestCase):
    def test_a_model_that_always_writes_a_long_reason_plays_whole_games_with_no_bad_turns(self):
        for profile in ('onestep_v9', 'full_v5_v9'):
            for fixture in CASES:
                out = tempfile.mkdtemp(prefix='scw-v1w-')
                with hs.StandinServer(policy=wordy_policy) as srv:
                    advisor = ha.Advisor('on_request', 'glm5.3', FakeAsk(), tempfile.mkdtemp(), fixture_id=fixture) if profile == 'full_v5_v9' else None
                    s = ep.run_episode(fixture, profile, base_url=srv.base_url, model_id=hs.MODEL_ID, out_dir=out, advisor=advisor)
                st_ = s['stats']
                self.assertEqual(st_['stop'], 'complete', (profile, fixture))
                self.assertEqual(st_['bad'], {}, (profile, fixture, st_['bad']))
                self.assertEqual(st_['fallback_days'], [])
                self.assertFalse(st_['harness_dominated'])


def reply(text='Wait one day; the key order still ships on time.'):
    body = {'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': text}}], 'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}}
    return 200, {'Content-Type': 'application/json'}, json.dumps(body).encode()


def typo_policy(req):
    """A refusal that is not about length: the quantity is a word, so Pi's own type check refuses the call before the manager. It does it every time."""
    msgs = req.get('messages') or []
    if msgs and msgs[-1].get('role') == 'tool':
        return hs.tool_step('mcp__world__propose_move', {'move': 'buy', 'choice': 'expedite', 'quantity': 'three'})
    m = LEGAL.search(last_user_text(req))
    moves = [x.strip() for x in m.group(1).split(',')] if m else []
    if 'plan' in moves:
        return hs.tool_step('mcp__world__propose_move', {'move': 'plan', 'text': 'watch the delay'})
    return hs.tool_step('mcp__world__propose_move', {'move': 'buy', 'choice': 'expedite', 'quantity': 'three'})


class RefusalsInARow(unittest.TestCase):
    def ev(self, *flags):
        return [{'type': 'message_end', 'message': {'role': 'toolResult', 'isError': f}} if f is not None else {'type': 'message_end', 'message': {'role': 'assistant'}} for f in flags]

    @SLOW
    @given(st.lists(st.sampled_from([True, False, None]), max_size=40))
    def test_it_counts_the_errors_since_the_last_success_and_never_raises(self, flags):
        from supplychainworld import pi_proposer_session as pps
        n = pps.refusals_in_a_row(self.ev(*flags))
        tool = [f for f in flags if f is not None]
        expected = 0
        for f in reversed(tool):
            if not f:
                break
            expected += 1
        self.assertEqual(n, expected)

    def test_malformed_events_are_ignored(self):
        from supplychainworld import pi_proposer_session as pps
        self.assertEqual(pps.refusals_in_a_row([{}, {'type': 'message_end'}, {'type': 'message_end', 'message': {}}]), 0)


@need_pi
class ARefusedCallThatIsNotAboutLength(unittest.TestCase):
    def test_the_turn_ends_after_three_refusals_and_the_normal_bad_proposal_rules_act(self):
        out = tempfile.mkdtemp(prefix='scw-v1r-')
        with hs.StandinServer(policy=typo_policy) as srv:
            s = ep.run_episode('s09-sudden-5d', 'onestep_v9', base_url=srv.base_url, model_id=hs.MODEL_ID, out_dir=out, advisor=None)
        st_ = s['stats']
        self.assertEqual(st_['bad'].get('no_proposal', 0) + st_['bad'].get('request_cap', 0), sum(st_['bad'].values()))
        self.assertNotIn('request_cap', st_['bad'], 'the turn must end at three refusals, well before the eight-request cap')
        self.assertGreater(st_['bad'].get('no_proposal', 0), 0)
        self.assertTrue(st_['fallback_days'])                 # three bad turns in a day: the normal fallback plays the day
        per_turn = st_['model_requests'] / max(1, st_['turns'])
        self.assertLessEqual(per_turn, 4.0, per_turn)


class TheAdviserModelReachesTheProvider(unittest.TestCase):
    """Through a REAL HttpTransport (the class the live run uses), not a fake function: the adviser's model is refused there until the full arm allows it."""

    def setUp(self):
        from provider_standin import ProviderStandin
        self.stand = ProviderStandin(edge=lambda req: reply())
        self.stand.__enter__()
        self.transports = lt.build_standin_transports({'sarvam': self.stand.url})
        self.addCleanup(self.stand.__exit__, None, None, None)

    def ask(self, model):
        body = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': 'hello'}], 'max_tokens': 16}).encode()
        return self.transports['sarvam']({'url': lt.ENDPOINTS['sarvam'], 'headers': {'Content-Type': 'application/json', 'Authorization': 'Bearer test-token-0000'}, 'body': body})

    def test_the_adviser_is_refused_before_and_answered_after_the_full_arm_allows_it(self):
        import v1_benchmark_episode as vbe
        self.assertEqual(self.ask('glm5.3')[0], 403)
        vbe.allow_advisor(self.transports, 'glm5.3')
        self.assertEqual(self.ask('glm5.3')[0], 200)

    def test_only_the_adviser_model_is_added_never_another_model(self):
        import v1_benchmark_episode as vbe
        vbe.allow_advisor(self.transports, 'glm5.3')
        self.assertEqual(self.ask('some-other-model')[0], 403)
        self.assertEqual(self.ask('glm5.3-flash')[0], 200)

    def test_a_transport_without_a_model_list_is_left_alone(self):
        import v1_benchmark_episode as vbe
        fake = {'sarvam': lambda request: (200, {}, b'{}')}
        vbe.allow_advisor(fake, 'glm5.3')
        self.assertNotIn('models', vars(fake['sarvam']))


class TheCounts(unittest.TestCase):
    def row(self, requests, shim, asked, kind='episode'):
        return {'kind': kind, 'model': 'm', 'provider': 'sarvam', 'fixture_id': 's09-sudden-5d', 'repeat': 1, 'arm': 'full', 'requests': requests,
                'advisor_requests': asked, 'advisor_answered': 0, 'accounting': {'sarvam': {'requests': shim}}, 'inr': 1.0,
                'row': {'completed': True, 'scored': True, 'metrics': {'otif_orders_met': 1, 'on_time_units': 4, 'net_cost': 1.0}}}

    def test_the_adviser_attempts_are_not_added_a_second_time(self):
        # the trial's full game on the short case: 17 requests reached the provider, 2 of them the adviser's (refused), the shim counted 17
        d = va.describe([self.row(17, 17, 2)], {'world': {'units_required': {'s09-sudden-5d': 4}}})['m']['full']
        self.assertTrue(d['request_count_equals_shim'])
        self.assertEqual(d['advisor_asked'], 2)
        self.assertEqual(d['advisor_answered'], 0)

    def test_a_real_difference_is_still_shown(self):
        d = va.describe([self.row(17, 19, 0)], {'world': {'units_required': {'s09-sudden-5d': 4}}})['m']['full']
        self.assertFalse(d['request_count_equals_shim'])


if __name__ == '__main__':
    unittest.main()
