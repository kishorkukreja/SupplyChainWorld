"""The plan gate and replan triggers (spec docs/harness-next-version-spec.md 4.6, acceptance H8). Stand-in models only.

Traceability:
  no world call before a plan is kept, for any model behaviour ........................ NoMoveBeforePlan (property)
  no plan after the bad-proposal limit: nothing is played and the episode stops ....... NoPlan
  a sensible model writes its plan on day 1 in every case ............................. PlanOnDay1 (end to end)
  a replan fires on exactly the four listed changes and never otherwise ............... ReplanRule (property)
  at most 3 replans; the kept plan is shown in later prompts .......................... ReplanRun
  the plan text is model-written: it lands only in its own field, capped, and plan takes no move fields  PlanText (fuzz)
"""
import json
import tempfile
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import v1_ledger as lg
from supplychainworld import v1_livelog as ll
from supplychainworld import v1_moves as mv
from supplychainworld import v1_turn_loop as tl
from supplychainworld import world_mcp_v9 as w9
from test_v1_turn_loop import DECISIONS, Policy, CountingPort, behaviour

PROP = settings(max_examples=20, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
CASES = ['s09-sudden-5d', 's09-warned-delayed-10d', 's09-warned-no-delay-10d', 's09-multitier-cancel-10d', 's09-alt-cheaper-10d']


class Planner(Policy):
    """Writes a plan when asked, otherwise behaves like the sensible stand-in. Records the prompts it was given."""

    def __init__(self, text='watch the delay and buy only if an order would be late'):
        self.text, self.prompts = text, []

    def ask(self, request):
        self.prompts.append((request.decision, request.prompt))
        if 'plan' in request.menu:
            return tl.TurnReply({'move': 'plan', 'text': self.text}, 1)
        return super().ask(request)


class Scripted:
    def __init__(self, answers):
        self.answers, self.turns = list(answers), 0

    def ask(self, request):
        a = self.answers[min(self.turns, len(self.answers) - 1)]
        self.turns += 1
        return tl.TurnReply(None, 1, cut=True) if a == 'CUT' else tl.TurnReply(a, 1)


def run(model, fixture='s09-sudden-5d', **kw):
    out = tempfile.mkdtemp(prefix='scw-plan-')
    session = w9.WorldSessionV9(w9.fixture_by_id(fixture), out)
    port = CountingPort(session)
    log_sink, ledger_sink = ll.MemorySink(), ll.MemorySink()
    loop = tl.TurnLoop(model, port, DECISIONS, ll.LogWriter(log_sink), ledger=lg.LedgerWriter(ledger_sink), plan_gate=True, **kw)
    summary = loop.run()
    session._write_episode()
    return summary, port, log_sink, ledger_sink, loop


def events(sink):
    return ll.parse(sink.lines)[0]


class NoMoveBeforePlan(unittest.TestCase):
    @given(st.lists(behaviour, min_size=1, max_size=10), st.sampled_from(CASES))
    @PROP
    def test_no_world_call_before_a_plan_is_kept(self, answers, fixture):
        summary, port, log, ledger, _ = run(Scripted(answers), fixture)
        ev = events(log)
        kinds = [e['kind'] for e in ev]
        self.assertEqual(ll.audit(log.lines), [])
        self.assertEqual(lg.verify(ledger.lines), [])
        if 'play_intent' in kinds:
            self.assertIn('plan', kinds)
            self.assertLess(kinds.index('plan'), kinds.index('play_intent'))
        else:
            self.assertEqual(port.plays, [])


class NoPlan(unittest.TestCase):
    def test_a_model_that_never_plans_plays_nothing_and_the_run_stops(self):
        for answers in ([{'move': 'end_day'}], [None], ['CUT'], [{'move': 'buy', 'choice': 'alternate', 'quantity': 4}], [{'move': 'plan'}]):
            summary, port, log, ledger, loop = run(Scripted(answers))
            self.assertEqual(summary['stop'], 'no_plan', answers)
            self.assertEqual(port.plays, [], answers)
            self.assertEqual(loop.plan_version, 0)
            self.assertEqual(lg.verify(ledger.lines), [], answers)
            self.assertEqual(ll.audit(log.lines), [], answers)


class PlanOnDay1(unittest.TestCase):
    def test_every_case_gets_a_plan_on_day_1_and_completes(self):
        for fixture in CASES:
            summary, port, log, ledger, loop = run(Planner(), fixture)
            plans = [e for e in events(log) if e['kind'] == 'plan']
            self.assertEqual(summary['stop'], 'complete', fixture)
            self.assertEqual(plans[0]['day'], 1, fixture)
            self.assertEqual(plans[0]['body']['kind'], 'first')
            self.assertEqual(lg.verify(ledger.lines), [], fixture)
            self.assertEqual(lg.rebuild_from_livelog(log.lines), [(e['body']['day'], e['body']['turn'], e['body']['move'], e['body']['outcome'])
                                                                  for e in lg.parse(ledger.lines)[0] if e['type'] == 'transition'], fixture)


def sig(notices=0, signals=0, cancelled=(), arrivals=None, budget_zero=False):
    return {'notices': notices, 'signals': signals, 'cancelled': sorted(cancelled), 'arrivals': dict(arrivals or {}), 'budget_zero': budget_zero}


signatures = st.builds(sig, st.integers(0, 3), st.integers(0, 3), st.lists(st.sampled_from(['O1', 'O2']), max_size=2, unique=True),
                       st.dictionaries(st.sampled_from(['primary', 'alt1', 'alt2']), st.integers(1, 6), max_size=3), st.booleans())


def brute_force(old, new):
    """The four causes, written again from the spec's sentence (not from the code)."""
    if new['notices'] > old['notices']:
        return True
    if new['signals'] > old['signals']:
        return True
    if any(c not in old['cancelled'] for c in new['cancelled']):
        return True
    if any(k in new['arrivals'] and new['arrivals'][k] != v for k, v in old['arrivals'].items()):
        return True
    return bool(new['budget_zero'] and not old['budget_zero'])


class ReplanRule(unittest.TestCase):
    @given(signatures, signatures)
    @settings(max_examples=300, deadline=None, derandomize=True)
    def test_a_replan_fires_on_exactly_the_four_changes(self, old, new):
        self.assertEqual(tl.replan_reason(old, new) is not None, brute_force(old, new))

    @given(signatures)
    @settings(max_examples=50, deadline=None, derandomize=True)
    def test_no_change_no_replan(self, s):
        self.assertIsNone(tl.replan_reason(s, s))

    def test_a_new_lot_bought_by_the_model_is_not_a_change(self):
        self.assertIsNone(tl.replan_reason(sig(arrivals={'primary': 4}), sig(arrivals={'primary': 4, 'alt1': 2})))

    def test_the_signature_reads_only_the_visible_view(self):
        self.assertEqual(tl.plan_signature({}), sig())
        self.assertEqual(tl.plan_signature({'state': 'x', 'rules': None}), sig())


class ReplanRun(unittest.TestCase):
    def test_replans_are_rare_bounded_and_the_plan_is_shown_later(self):
        for fixture in CASES:
            model = Planner()
            summary, port, log, ledger, loop = run(model, fixture)
            plans = [e['body'] for e in events(log) if e['kind'] == 'plan']
            self.assertLessEqual(sum(1 for p in plans if p['kind'] == 'replan'), tl.MAX_REPLANS, fixture)
            self.assertEqual([p['version'] for p in plans], list(range(1, len(plans) + 1)))
            later = [prompt for decision, prompt in model.prompts if decision != 'plan']
            self.assertTrue(later and all('Your plan (version' in p for p in later), fixture)
            for p in plans[1:]:
                self.assertTrue(any(c in p['why'] for c in ('signal or notice', 'cancelled', 'arrival day', 'budget')), p['why'])

    def test_the_delayed_case_replans_when_the_notice_arrives(self):
        _, _, log, _, _ = run(Planner(), 's09-warned-delayed-10d')
        kinds = [e['body']['kind'] for e in events(log) if e['kind'] == 'plan']
        self.assertEqual(kinds[0], 'first')
        self.assertIn('replan', kinds)


class PlanText(unittest.TestCase):
    @given(st.text(max_size=300))
    @PROP
    def test_text_lands_only_in_its_field_and_is_capped(self, text):
        marker = 'ZZPLAN ' + text
        summary, port, log, ledger, _ = run(Planner(text=marker[:1000]))
        for e in events(log):
            body = dict(e['body'])
            body.pop('text_model_written', None)
            self.assertNotIn('ZZPLAN', json.dumps(body))
        self.assertNotIn('ZZPLAN', '\n'.join(ledger.lines))
        self.assertEqual(ll.audit(log.lines), [])

    def test_plan_parsing(self):
        ok = mv.parse_proposal({'move': 'plan', 'text': 'watch the delay'})
        self.assertEqual(ok.move, mv.Plan('watch the delay'))
        for bad, code in ((({'move': 'plan'}), mv.BAD_TEXT), ({'move': 'plan', 'text': ''}, mv.BAD_TEXT), ({'move': 'plan', 'text': '   '}, mv.BAD_TEXT),
                          ({'move': 'plan', 'text': 5}, mv.BAD_TEXT), ({'move': 'plan', 'text': 'x', 'quantity': 1}, mv.EXTRA_FIELD),
                          ({'move': 'end_day', 'text': 'x'}, mv.EXTRA_FIELD), ({'move': 'pass', 'text': 'x'}, mv.EXTRA_FIELD)):
            self.assertEqual(mv.parse_proposal(bad).code, code, bad)

    def test_a_long_plan_is_cut_not_refused(self):
        p = mv.parse_proposal({'move': 'plan', 'text': 'w ' * 400})
        self.assertIsInstance(p, mv.Proposal)
        self.assertLessEqual(len(p.move.text.split()), mv.PLAN_MAX_WORDS)

    def test_a_plan_is_not_a_move_on_an_ordinary_turn(self):
        self.assertEqual(mv.in_menu(mv.Plan('x'), frozenset({'pass', 'buy'})).code, mv.NOT_IN_MENU)


if __name__ == '__main__':
    unittest.main()
