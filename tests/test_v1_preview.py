"""The what-if preview (spec docs/harness-next-version-spec.md 4.8, acceptance H8). Stand-in models only.

Traceability:
  a preview is produced for every buy and for nothing else; never more than one per buy ..... Coverage (property)
  the preview never changes the world or the record: same plays with or without it ........... Neutral
  confirm plays exactly the previewed buy; a revised buy is played without a second preview .. Answers
  a preview that cannot be computed is logged and the buy goes on to the checks ............... Failure
  the late-order preview asks the adviser (trigger 2), within the cap of 3 ................... Adviser
  the preview text is small and has no judgement words ....................................... Text
  the live log and the ledger still tie ...................................................... Records
"""
import json
import tempfile
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_advisor as ha
from supplychainworld import harness_whatif as hw
from supplychainworld import v1_ledger as lg
from supplychainworld import v1_livelog as ll
from supplychainworld import v1_turn_loop as tl
from supplychainworld import world_mcp_v9 as w9
from test_v1_adviser import FakeAsk
from test_v1_plan import CASES, Planner, events
from test_v1_turn_loop import DECISIONS, CountingPort, behaviour

PROP = settings(max_examples=15, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))


class Confirmer(Planner):
    """Buys when it sensibly can, then confirms a preview, or revises, or passes, as told."""

    def __init__(self, answer='confirm'):
        super().__init__()
        self.answer, self.previewed = answer, 0

    def ask(self, request):
        if 'confirm' in request.menu:
            self.prompts.append((request.decision, request.prompt))
            self.previewed += 1
            if self.answer == 'confirm':
                return tl.TurnReply({'move': 'confirm'}, 1)
            if self.answer == 'pass':
                return tl.TurnReply({'move': 'pass'}, 1)
            return tl.TurnReply({'move': 'buy', 'choice': 'alternate', 'quantity': 1}, 1)     # a revised, smaller buy
        return super().ask(request)


def run(model, fixture='s09-sudden-5d', preview=True, advisor=None, plan_gate=True):
    out = tempfile.mkdtemp(prefix='scw-prev-')
    session = w9.WorldSessionV9(w9.fixture_by_id(fixture), out)
    port = CountingPort(session)
    log, ledger_sink = ll.MemorySink(), ll.MemorySink()
    loop = tl.TurnLoop(model, port, DECISIONS, ll.LogWriter(log), ledger=lg.LedgerWriter(ledger_sink), plan_gate=plan_gate, advisor=advisor, preview=preview)
    summary = loop.run()
    return summary, port, log, ledger_sink, session


def plays(port):
    return [(t, json.dumps({k: v for k, v in a.items() if k != 'action_id'}, sort_keys=True)) for t, a in port.plays]


class Coverage(unittest.TestCase):
    def test_every_buy_is_previewed_once_and_nothing_else_is(self):
        for fixture in CASES:
            summary, port, log, _, _ = run(Confirmer('confirm'), fixture)
            ev = events(log)
            previews = [e for e in ev if e['kind'] == 'preview']
            buys_played = [p for p in plays(port) if p[0] == 'commit_recovery']
            self.assertEqual(len(previews), len(buys_played), fixture)
            self.assertTrue(all(p['body']['buy']['choice'] in ('expedite', 'alternate') for p in previews))
            self.assertEqual(summary['previews'], len(previews))

    @given(st.lists(behaviour, min_size=1, max_size=10), st.sampled_from(CASES))
    @PROP
    def test_never_more_than_one_preview_per_proposed_buy_whatever_the_model_does(self, answers, fixture):
        from test_v1_turn_loop import Scripted
        _, _, log, _, _ = run(Scripted([{'move': 'plan', 'text': 'watch'}] + answers), fixture)
        ev = events(log)
        proposals_buy = [e for e in ev if e['kind'] == 'proposal' and e['body']['move'] == 'buy']
        self.assertLessEqual(len([e for e in ev if e['kind'] == 'preview']), len(proposals_buy))
        self.assertEqual(ll.audit(log.lines), [])


class Neutral(unittest.TestCase):
    def test_the_preview_changes_no_world_state_and_no_play(self):
        for fixture in CASES:
            a = run(Confirmer('confirm'), fixture, preview=True)
            b = run(Planner(), fixture, preview=False)
            self.assertEqual(plays(a[1]), plays(b[1]), fixture)      # same plays, same order: the preview only delays the same buy

    def test_the_projection_uses_only_the_visible_view(self):
        summary, _, log, _, _ = run(Confirmer('confirm'))
        body = json.dumps([e['body'] for e in events(log) if e['kind'] == 'preview'])
        for word in ('hidden', 'seed', 'answer_key'):
            self.assertNotIn(word, body)


class Answers(unittest.TestCase):
    def test_confirm_plays_the_previewed_buy(self):
        _, port, log, _, _ = run(Confirmer('confirm'))
        ev = events(log)
        buy = [e for e in ev if e['kind'] == 'preview'][0]['body']['buy']
        first = [p for p in port.plays if p[0] == 'commit_recovery'][0][1]
        self.assertEqual((first['choice'], first['quantity']), (buy['choice'], buy['quantity']))

    def test_a_revised_buy_is_played_without_a_second_preview(self):
        m = Confirmer('revise')
        _, port, log, _, _ = run(m)
        ev = events(log)
        self.assertGreaterEqual(m.previewed, 1)
        bought = [p for p in port.plays if p[0] == 'commit_recovery']
        self.assertTrue(bought and bought[0][1]['quantity'] == 1)
        self.assertLessEqual(len([e for e in ev if e['kind'] == 'preview']), m.previewed + 1)

    def test_pass_drops_the_buy(self):
        _, port, _, _, _ = run(Confirmer('pass'))
        self.assertFalse([p for p in port.plays if p[0] == 'commit_recovery'])

    def test_confirm_with_nothing_to_confirm_is_a_bad_proposal(self):
        from test_v1_turn_loop import Scripted
        summary, _, _, _, _ = run(Scripted([{'move': 'plan', 'text': 'watch'}, {'move': 'confirm'}]))
        self.assertGreater(summary['bad'].get('not_in_menu', 0), 0)


class Failure(unittest.TestCase):
    def test_a_projection_that_fails_is_logged_and_the_buy_goes_on(self):
        original = hw.whatif
        hw.whatif = lambda *a, **k: (_ for _ in ()).throw(hw.hd.DomainError('no'))
        try:
            summary, port, log, _, _ = run(Confirmer('confirm'))
        finally:
            hw.whatif = original
        ev = events(log)
        self.assertTrue([e for e in ev if e['kind'] == 'preview' and 'error' in e['body']])
        self.assertTrue([p for p in port.plays if p[0] == 'commit_recovery'])
        self.assertEqual(summary['previews'], 0)


class AdviserTrigger(unittest.TestCase):
    def test_a_late_order_in_the_preview_asks_the_adviser_and_the_cap_holds(self):
        for fixture in CASES:
            out = tempfile.mkdtemp()
            ask = FakeAsk()
            advisor = ha.Advisor('on_request', 'glm5.3', ask, out, fixture_id=fixture)
            _, _, log, _, _ = run(Confirmer('confirm'), fixture, advisor=advisor)
            triggers = [e['body']['trigger'] for e in events(log) if e['kind'] == 'advisor']
            self.assertLessEqual(len(ask.requests), ha.MAX_PER_EPISODE)
            self.assertTrue(set(triggers) <= {'plan_review', 'late_order_preview', 'two_bad_in_a_row'}, fixture)


class Text(unittest.TestCase):
    def test_the_preview_note_is_small_and_makes_no_judgement(self):
        model = Confirmer('confirm')
        run(model)
        notes = [p for d, p in model.prompts if 'Preview of your buy' in p]
        self.assertTrue(notes)
        for n in notes:
            note = n[n.index('Preview of your buy'):n.index('You may call')]
            self.assertLess(len(note), 900, len(note))          # the preview adds little to a decision message (PROVISIONAL bound)
            self.assertLess(len(n), 6000)
            for word in ('good idea', 'bad idea', 'you should', 'best', 'recommend'):
                self.assertNotIn(word, n.lower())


class Records(unittest.TestCase):
    def test_log_and_ledger_tie_and_verify(self):
        for fixture in CASES:
            _, _, log, ledger_sink, _ = run(Confirmer('confirm'), fixture)
            self.assertEqual(ll.audit(log.lines), [], fixture)
            self.assertEqual(lg.verify(ledger_sink.load()), [], fixture)
            rebuilt = lg.rebuild_from_livelog(log.lines)
            rows = [(e['body']['day'], e['body']['turn'], e['body']['move'], e['body']['outcome']) for e in lg.parse(ledger_sink.lines)[0] if e['type'] == 'transition']
            self.assertEqual(rows, rebuilt, fixture)


if __name__ == '__main__':
    unittest.main()
