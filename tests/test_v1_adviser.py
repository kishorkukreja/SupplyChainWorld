"""The adviser triggers (spec docs/harness-next-version-spec.md 4.7, acceptance H9). Stand-in models and a stand-in adviser only.

Traceability:
  calls never exceed 3 in an episode, whatever the model does ................................. Limits (property)
  every call has a logged trigger: a plan review once, or two bad proposals in a row ........... Triggers
  the request is a function of the visible view and the world's refusal lines only: no model text reaches it  Request (fuzz)
  advice text is capped, shown once in the next prompt, and cannot change a move ............... Advice
  the model is given no tool to ask: it never sees the adviser, so 'never asked' cannot recur .... NoTool
"""
import json
import tempfile
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_advisor as ha
from supplychainworld import v1_ledger as lg
from supplychainworld import v1_livelog as ll
from supplychainworld import v1_turn_loop as tl
from supplychainworld import world_mcp_proposer as wp
from supplychainworld import world_mcp_v9 as w9
from test_v1_plan import CASES, Planner, Scripted, events
from test_v1_turn_loop import DECISIONS, CountingPort, behaviour

PROP = settings(max_examples=15, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))


class FakeAsk:
    """The adviser's network edge: records every request, answers with a fixed text."""

    def __init__(self, text='Protect the key order first.'):
        self.requests, self.text = [], text

    def __call__(self, request):
        self.requests.append(request)
        return self.text, {'prompt_tokens': 10, 'completion_tokens': 5}


def run(model, fixture='s09-sudden-5d', ask=None, plan_gate=True):
    out = tempfile.mkdtemp(prefix='scw-adv-')
    session = w9.WorldSessionV9(w9.fixture_by_id(fixture), out)
    port = CountingPort(session)
    ask = ask or FakeAsk()
    advisor = ha.Advisor('on_request', 'glm5.3', ask, out, fixture_id=fixture)
    log = ll.MemorySink()
    loop = tl.TurnLoop(model, port, DECISIONS, ll.LogWriter(log), ledger=lg.LedgerWriter(ll.MemorySink()), plan_gate=plan_gate, advisor=advisor)
    summary = loop.run()
    return summary, port, log, ask, loop


class Triggers(unittest.TestCase):
    def test_a_sensible_model_triggers_only_the_plan_review(self):
        for fixture in CASES:
            summary, _, log, ask, _ = run(Planner(), fixture)
            calls = [e['body'] for e in events(log) if e['kind'] == 'advisor']
            self.assertEqual([c['trigger'] for c in calls], ['plan_review'], fixture)
            self.assertEqual(len(ask.requests), 1)

    def test_two_bad_proposals_in_a_row_ask_once_and_the_count_restarts(self):
        class TwoBadThenGood(Planner):
            def __init__(self):
                super().__init__()
                self.bad_left = 2

            def ask(self, request):
                if 'plan' not in request.menu and self.bad_left:
                    self.bad_left -= 1
                    return tl.TurnReply({'move': 'nonsense'}, 1)
                return super().ask(request)
        _, _, log, ask, _ = run(TwoBadThenGood())
        triggers = [e['body']['trigger'] for e in events(log) if e['kind'] == 'advisor']
        self.assertEqual(triggers[:2], ['plan_review', 'two_bad_in_a_row'])

    def test_one_bad_proposal_is_not_enough(self):
        class OneBad(Planner):
            done = False

            def ask(self, request):
                if 'plan' not in request.menu and not self.done:
                    self.done = True
                    return tl.TurnReply({'move': 'nonsense'}, 1)
                return super().ask(request)
        _, _, log, _, _ = run(OneBad())
        self.assertEqual([e['body']['trigger'] for e in events(log) if e['kind'] == 'advisor'], ['plan_review'])


class Limits(unittest.TestCase):
    @given(st.lists(behaviour, min_size=1, max_size=10), st.sampled_from(CASES))
    @PROP
    def test_never_more_than_three_calls_and_each_has_a_logged_trigger(self, answers, fixture):
        model = Scripted(['PLANNER'] + answers) if False else Scripted([{'move': 'plan', 'text': 'watch it'}] + answers)
        summary, _, log, ask, loop = run(model, fixture)
        calls = [e['body'] for e in events(log) if e['kind'] == 'advisor']
        accepted = [c for c in calls if c['accepted']]
        self.assertLessEqual(len(accepted), ha.MAX_PER_EPISODE)
        self.assertLessEqual(len(ask.requests), ha.MAX_PER_EPISODE)
        self.assertTrue(all(c['trigger'] in ('plan_review', 'two_bad_in_a_row') for c in calls))
        self.assertEqual(ll.audit(log.lines), [])


class Request(unittest.TestCase):
    @given(st.text(max_size=200))
    @PROP
    def test_nothing_the_model_wrote_reaches_the_adviser(self, text):
        marker = 'ZZMODEL ' + text
        ask = FakeAsk()

        class Writer(Planner):
            def ask(self, request):
                if 'plan' in request.menu:
                    return tl.TurnReply({'move': 'plan', 'text': marker[:500], 'reason': marker[:190]}, 1)
                return tl.TurnReply({'move': 'nonsense', 'reason': marker[:190]}, 1)
        run(Writer(), ask=ask)
        self.assertTrue(ask.requests)
        for r in ask.requests:
            self.assertNotIn('ZZMODEL', json.dumps(r))

    def test_the_request_is_the_view_and_refusal_lines_only(self):
        ask = FakeAsk()
        run(Planner(), ask=ask)
        user = ask.requests[0]['messages'][1]['content']
        self.assertTrue(user.startswith('STATE (what the agent sees):'))
        self.assertNotIn('"last_outcome"', user)


class Advice(unittest.TestCase):
    def test_advice_is_capped_and_shown_once_and_changes_no_move(self):
        long = 'ADV ' + 'x' * 5000
        with_adv = run(Planner(), ask=FakeAsk(long))
        without = run(Planner(), ask=FakeAsk('ok'))
        self.assertEqual(with_adv[1].plays, without[1].plays)
        logged = [e['body']['advice_text'] for e in events(with_adv[2]) if e['kind'] == 'advisor' and e['body']['accepted']]
        self.assertTrue(logged and all(len(a) <= tl.ADVICE_NOTE_CHARS for a in logged))

    def test_the_prompt_after_the_call_carries_the_advice_once(self):
        model = Planner()
        run(model, ask=FakeAsk('Protect the key order first.'))
        shown = [p for d, p in model.prompts if 'Protect the key order first.' in p]
        self.assertEqual(len(shown), 1)


class NoTool(unittest.TestCase):
    def test_the_model_is_not_offered_an_adviser_tool(self):
        self.assertNotIn(ha.TOOL_NAME, [t['name'] for t in wp.proposer_tools()])
        self.assertNotIn('advis', json.dumps(wp.proposer_tools()).lower())

    def test_without_an_advisor_nothing_is_asked(self):
        _, _, log, _, _ = run(Planner(), plan_gate=True) if False else (None, None, ll.MemorySink(), None, None)
        out = tempfile.mkdtemp()
        session = w9.WorldSessionV9(w9.fixture_by_id('s09-sudden-5d'), out)
        sink = ll.MemorySink()
        tl.TurnLoop(Planner(), CountingPort(session), DECISIONS, ll.LogWriter(sink), plan_gate=True).run()
        self.assertFalse([e for e in events(sink) if e['kind'] == 'advisor'])


if __name__ == '__main__':
    unittest.main()


class PromptSize(unittest.TestCase):
    def test_decision_messages_stay_small_and_are_counted(self):
        for fixture in CASES:
            summary, _, _, _, loop = run(Planner(), fixture)
            self.assertGreater(summary['prompt_chars'], 0)
            self.assertLess(summary['max_prompt_chars'], 6000, fixture)      # one decision's message, PROVISIONAL bound
            self.assertLessEqual(summary['prompt_chars'], summary['max_prompt_chars'] * summary['turns'])
