"""Conformance: real live logs obey the transition rules of docs/tla/ManagerLoop.tla (acceptance H14).

The TLA+ model shows the loop's rules cannot be broken by any model behaviour. This test ties the Python loop to that model from the outside: it
reads only the live log (an independent reading, nothing imported from the loop) and checks each rule the model states, over arbitrary model
behaviour. A mismatch means the code or the model is wrong; either way the claim "the loop obeys the model" would be false.
"""
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import v1_livelog as ll
from test_v1_turn_loop import FIX, Policy, Scripted, behaviour, run

BAD_LIMIT, MAX_TURNS = 3, 12
PROP = settings(max_examples=25, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))


def model_problems(lines):
    """Rules of ManagerLoop.tla, read off a live log. Returns the problems found; empty means the log is a behaviour of the model."""
    events, bad_lines = ll.parse(lines)
    problems = list(bad_lines)
    day = None
    bad = turns = 0
    closed = False
    plays_this_turn, intents = {}, set()
    for e in events:
        k, d, t, body = e['kind'], e['day'], e['turn'], e['body']
        if d is not None and d != day:
            if day is not None and not closed:
                problems.append('day %s was left without end_day or the fallback' % day)
            day, bad, turns, closed = d, 0, 0, False
        if k == 'turn_start':
            turns += 1
            if bad >= BAD_LIMIT:
                problems.append('day %s: a turn started after %d bad proposals' % (d, bad))
            if closed:
                problems.append('day %s: a turn started after the day was closed' % d)
            if turns > MAX_TURNS:
                problems.append('day %s: more than %d turns' % (d, MAX_TURNS))
        elif k == 'bad_proposal':
            bad += 1
            if bad > BAD_LIMIT:
                problems.append('day %s: %d bad proposals' % (d, bad))
        elif k == 'play_intent':
            intents.add((d, t, e.get('action_id')))
        elif k == 'play_result':
            if (d, t, e.get('action_id')) not in intents:
                problems.append('day %s turn %s: a world call without its logged intent first' % (d, t))
            plays_this_turn[(d, t)] = plays_this_turn.get((d, t), 0) + 1
            if plays_this_turn[(d, t)] > 1:
                problems.append('day %s turn %s: more than one world change in a turn' % (d, t))
            aid = str(e.get('action_id') or '')
            if body.get('accepted') and (aid.endswith('-fb') or _is_end_day(events, d, t)):
                closed = True
        elif k == 'fallback':
            why = body.get('why')
            if why == 'bad proposals' and bad < BAD_LIMIT:
                problems.append('day %s: fallback for bad proposals after only %d' % (d, bad))
            if why not in ('bad proposals', 'no legal move closed the day'):
                problems.append('day %s: fallback for an unknown reason %r' % (d, why))
    return problems


def _is_end_day(events, d, t):
    return any(x['kind'] == 'proposal' and x['day'] == d and x['turn'] == t and x['body'].get('move') == 'end_day' for x in events)


class Conformance(unittest.TestCase):
    def test_sensible_run(self):
        _, _, sink, _ = run(Policy())
        self.assertEqual(model_problems(sink.lines), [])

    @given(st.lists(behaviour, min_size=1, max_size=8), st.sampled_from(['s09-sudden-5d', 's09-warned-delayed-10d', 's09-multitier-cancel-10d']))
    @PROP
    def test_any_behaviour(self, answers, fixture):
        _, _, sink, _ = run(Scripted(answers), fixture)
        self.assertEqual(model_problems(sink.lines), [])

    def test_the_checker_itself_sees_breaks(self):
        _, _, sink, _ = run(Policy())
        events, _ = ll.parse(sink.lines)
        # a log where an intent line is removed must be reported
        lines = [l for l in sink.lines if '"kind": "play_intent"' not in l and '"kind":"play_intent"' not in l]
        self.assertTrue(model_problems(lines))


if __name__ == '__main__':
    unittest.main()
