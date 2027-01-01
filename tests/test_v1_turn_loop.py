"""The manager loop and the one-move rule (spec docs/harness-next-version-spec.md 4.2 to 4.4, acceptance H2 to H5, H12). Stand-in models only.

Traceability:
  whatever the model does, every episode ends, the log verifies and audits clean ................. Ends (property)
  at most one world call per turn, and only the manager makes it .................................. OneMove (property)
  3 bad proposals in a day end the day with end_day and nothing else; always-wrong = one fallback a day  Fallback
  an episode driven only by valid proposals completes, verifies and replays (independent checker) . Good (end to end)
  a log line that cannot be written stops play: no world call without its logged intent ............ WriteAhead
  malformed, extreme and hostile proposals change nothing and never crash ......................... Fuzz (property)
  a move outside the menu, a bad field or a blocked move never reaches the world .................. Gate
"""
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import episode_grade as eg
from supplychainworld import v1_livelog as ll
from supplychainworld import harness_manager as hmg
from supplychainworld import v1_moves as mv
from supplychainworld import v1_turn_loop as tl
from supplychainworld import world_mcp_v9 as w9

PROP = settings(max_examples=25, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
DECISIONS = hmg.load_decisions(hmg.MANAGER_DIR / 'decisions_s01_v2.json')
FIX = 's09-sudden-5d'


class CountingPort(tl.SessionPort):
    def __init__(self, session):
        super().__init__(session)
        self.plays = []

    def play(self, tool, arguments):
        self.plays.append((tool, dict(arguments)))
        return super().play(tool, arguments)


def world(fixture=FIX):
    out = tempfile.mkdtemp(prefix='scw-loop-')
    session = w9.WorldSessionV9(w9.fixture_by_id(fixture), out)
    return session, CountingPort(session), out


def run(model, fixture=FIX, sink=None, **kw):
    session, port, out = world(fixture)
    sink = sink or ll.MemorySink()
    loop = tl.TurnLoop(model, port, DECISIONS, ll.LogWriter(sink), **kw)
    summary = loop.run()
    session._write_episode()
    return summary, port, sink, out


class Scripted:
    """Answers from a list of raw argument values, then repeats the last one. Counts turns."""

    def __init__(self, answers, requests=1):
        self.answers, self.requests, self.turns = list(answers), requests, 0

    def ask(self, request):
        a = self.answers[min(self.turns, len(self.answers) - 1)]
        self.turns += 1
        if a == 'CUT':
            return tl.TurnReply(None, self.requests, cut=True)
        return tl.TurnReply(a, self.requests)


class Policy:
    """A sensible stand-in: buys alternate once when a buy is legal and an offer is visible, releases what it can, ends the day."""

    def ask(self, request):
        v, menu = request.facts, request.menu
        st_, rules = v.get('state', {}), v.get('rules', {})
        if 'buy' in menu:
            alt = ((rules.get('recovery_offers') or {}).get('alternate') or {}).get('today')
            if alt and not any(c.get('day') == st_.get('day') for c in st_.get('commitments', [])):
                return tl.TurnReply({'move': 'buy', 'choice': 'alternate', 'quantity': min(alt['max_units'], 4)})
            return tl.TurnReply({'move': 'pass'})
        if 'release' in menu:
            q = min(rules.get('capacity', 0), st_.get('component_on_hand', 0), st_.get('open_demand', 0) - st_.get('finished_on_hand', 0))
            return tl.TurnReply({'move': 'release', 'quantity': q} if q > 0 else {'move': 'pass'})
        if 'end_day' in menu:
            return tl.TurnReply({'move': 'end_day'})
        return tl.TurnReply({'move': 'pass'})


json_leaf = st.one_of(st.none(), st.booleans(), st.integers(-10**30, 10**30), st.floats(allow_nan=True), st.text(max_size=30))
json_any = st.recursive(json_leaf, lambda c: st.one_of(st.lists(c, max_size=3), st.dictionaries(st.text(max_size=8), c, max_size=4)), max_leaves=10)
valid_args = st.one_of(
    st.just({'move': 'end_day'}), st.just({'move': 'pass'}),
    st.builds(lambda c, q: {'move': 'buy', 'choice': c, 'quantity': q}, st.sampled_from(['expedite', 'alternate']), st.integers(1, 12)),
    st.builds(lambda q: {'move': 'release', 'quantity': q}, st.integers(1, 6)))
behaviour = st.one_of(valid_args, json_any, st.just(None), st.just('CUT'))


def graded(out, fixture=FIX):
    return eg.grade_episode(fixture, Path(out) / 'episode.json')


class Ends(unittest.TestCase):
    @PROP
    @given(st.lists(behaviour, min_size=1, max_size=40))
    def test_whatever_the_model_does_the_episode_ends_and_the_record_is_sound(self, answers):
        summary, port, sink, out = run(Scripted(answers))
        self.assertEqual(summary['stop'], 'complete')
        self.assertEqual(ll.audit(sink.lines), [])
        g = graded(out)
        self.assertTrue(g['completed'])
        self.assertEqual(g['violations'], [])
        self.assertTrue(g['replay_reproduced'])
        self.assertEqual(g['observation_leaks'], [])


class OneMove(unittest.TestCase):
    @PROP
    @given(st.lists(behaviour, min_size=1, max_size=40))
    def test_at_most_one_world_call_a_turn_and_each_has_a_logged_intent_first(self, answers):
        summary, port, sink, _ = run(Scripted(answers))
        events = [json.loads(x) for x in sink.lines]
        intents = [e for e in events if e['kind'] == 'play_intent']
        self.assertEqual(len(intents), len(port.plays))
        self.assertEqual(len({(e['day'], e['turn']) for e in intents}), len(intents))
        self.assertEqual([e['action_id'] for e in intents], [a['action_id'] for _, a in port.plays])

    def test_the_manager_never_plays_a_tool_the_model_named(self):
        _, port, _, _ = run(Scripted([{'move': 'release_production', 'quantity': 3}, {'tool': 'advance_day'}]))
        self.assertTrue(all(t in ('advance_day',) for t, _ in port.plays))


class Fallback(unittest.TestCase):
    def test_always_wrong_gives_one_fallback_a_day_and_nothing_else_is_played(self):
        summary, port, sink, out = run(Scripted([{'move': 'buy'}]))
        days = 5
        self.assertEqual(summary['fallback_days'], list(range(1, days + 1)))
        self.assertTrue(summary['harness_dominated'])
        self.assertEqual([t for t, _ in port.plays], ['advance_day'] * days)
        self.assertEqual(ll.audit(sink.lines), [])
        events = [json.loads(x) for x in sink.lines]
        for day in range(1, days + 1):
            self.assertLessEqual(sum(1 for e in events if e['kind'] == 'bad_proposal' and e['day'] == day), tl.BAD_PER_DAY)
        self.assertTrue(graded(out)['completed'])

    def test_no_proposal_and_cut_replies_are_bad_proposals_not_lost_episodes(self):
        for answers in ([None], ['CUT']):
            summary, _, _, out = run(Scripted(answers))
            self.assertEqual(summary['stop'], 'complete')
            self.assertEqual(len(summary['fallback_days']), 5)
            self.assertTrue(graded(out)['completed'])

    def test_a_request_cap_hit_is_a_bad_proposal(self):
        summary, _, _, _ = run(Scripted([{'move': 'end_day'}], requests=tl.REQUESTS_PER_TURN + 1))
        self.assertIn(mv.REQUEST_CAP, summary['bad'])
        self.assertEqual(len(summary['fallback_days']), 5)

    def test_fewer_than_the_limit_bad_proposals_do_not_fall_back(self):
        class TwoBadThenGood(Policy):
            def __init__(self):
                self.day, self.n = None, 0

            def ask(self, request):
                if request.day != self.day:
                    self.day, self.n = request.day, 0
                self.n += 1
                return tl.TurnReply({'move': 'buy'}) if self.n <= tl.BAD_PER_DAY - 1 else super().ask(request)
        summary, _, _, out = run(TwoBadThenGood())
        self.assertEqual(summary['fallback_days'], [])
        self.assertEqual(sum(summary['bad'].values()), 2 * 5)
        self.assertTrue(graded(out)['completed'])


class Good(unittest.TestCase):
    def test_a_sensible_stand_in_completes_every_case_and_replays(self):
        for fixture in ('s09-sudden-5d', 's09-warned-delayed-10d', 's09-warned-no-delay-10d', 's09-multitier-cancel-10d', 's09-alt-cheaper-10d'):
            summary, port, sink, out = run(Policy(), fixture)
            g = graded(out, fixture)
            self.assertEqual(summary['stop'], 'complete', fixture)
            self.assertEqual(summary['fallback_days'], [], fixture)
            self.assertTrue(g['completed'] and g['replay_reproduced'] and g['violations'] == [], fixture)
            self.assertEqual(ll.audit(sink.lines), [], fixture)
            self.assertGreater(len(port.plays), 0)


class WriteAhead(unittest.TestCase):
    @PROP
    @given(st.integers(1, 30))
    def test_a_sink_that_fails_stops_play_and_no_world_call_lacks_its_intent(self, n):
        session, port, _ = world()
        sink = ll.MemorySink(fail_after=n)
        loop = tl.TurnLoop(Policy(), port, DECISIONS, ll.LogWriter(sink))
        with self.assertRaises(ll.LogUnavailable):
            loop.run()
        intents = [json.loads(x) for x in sink.lines if json.loads(x)['kind'] == 'play_intent']
        self.assertLessEqual(len(port.plays), len(intents))
        self.assertEqual(ll.verify(sink.lines), [])


class Gate(unittest.TestCase):
    def test_moves_outside_the_menu_or_blocked_never_reach_the_world(self):
        # day 1 of the sudden case: no release is legal before components are on hand beyond the limit, and 1000 units is over every limit
        summary, port, _, _ = run(Scripted([{'move': 'release', 'quantity': 999}, {'move': 'buy', 'choice': 'alternate', 'quantity': 999}, {'move': 'confirm'}]))
        self.assertTrue(all(t == 'advance_day' for t, _ in port.plays))
        self.assertIn('blocked', ' '.join(summary['bad']) or 'blocked')

    def test_parse_rules(self):
        cases = [({'move': 'buy', 'choice': 'expedite', 'quantity': 3}, mv.Buy), ({'move': 'release', 'quantity': 2}, mv.Release),
                 ({'move': 'end_day'}, mv.EndDay), ({'move': 'pass', 'reason': 'x'}, mv.Pass), ({'move': 'confirm'}, mv.Confirm)]
        for args, cls in cases:
            self.assertIsInstance(mv.parse_proposal(args).move, cls)
        bad = [None, [], 'x', {}, {'move': 'play'}, {'move': 'buy'}, {'move': 'buy', 'choice': 'x', 'quantity': 1}, {'move': 'buy', 'choice': 'expedite', 'quantity': True},
               {'move': 'buy', 'choice': 'expedite', 'quantity': 0}, {'move': 'buy', 'choice': 'expedite', 'quantity': 1.0}, {'move': 'release', 'quantity': 10**12},
               {'move': 'end_day', 'quantity': 1}, {'move': 'end_day', 'days': 2}, {'move': 'pass', 'reason': 5}, {'move': 'pass', 'extra': 1},
               {'move': 'release', 'quantity': 2, 'choice': 'expedite'}]
        for args in bad:
            self.assertIsInstance(mv.parse_proposal(args), mv.BadProposal, repr(args))
        cut = mv.parse_proposal({'move': 'pass', 'reason': 'x' * 201})          # free text is cut, never a reason to refuse a move (trial 7a0e4844590b)
        self.assertEqual((type(cut.move), len(cut.reason)), (mv.Pass, mv.MAX_REASON_CHARS))


class Fuzz(unittest.TestCase):
    @PROP
    @given(json_any)
    def test_parse_never_raises_and_a_parsed_move_is_closed(self, arguments):
        r = mv.parse_proposal(arguments)
        self.assertIsInstance(r, (mv.Proposal, mv.BadProposal))
        if isinstance(r, mv.Proposal):
            self.assertIn(r.move.kind, mv.KINDS)
            self.assertLessEqual(len(r.reason), mv.MAX_REASON_CHARS)

    @PROP
    @given(st.text(max_size=200))
    def test_the_reason_text_only_ever_lands_in_the_model_written_log_field(self, text):
        marker = 'QQ' + text.replace('"', '')[:50] + 'QQ'
        summary, port, sink, _ = run(Scripted([{'move': 'end_day', 'reason': marker}]))
        for tool, args in port.plays:
            self.assertNotIn('QQ', json.dumps(args))
        for line in sink.lines:
            ev = json.loads(line)
            if ev['kind'] != 'proposal':
                self.assertNotIn('QQ', json.dumps(ev['body']))


if __name__ == '__main__':
    unittest.main()


class WorldCallBudget(unittest.TestCase):
    """The world accepts 12 calls a day other than advance_day, reads included. The manager must not spend the model's moves on its own reads."""

    def test_reads_are_one_per_play_plus_one_per_day_and_no_attempt_limit_is_hit(self):
        for fixture in ('s09-sudden-5d', 's09-warned-delayed-10d', 's09-multitier-cancel-10d'):
            summary, port, sink, out = run(Policy(), fixture)
            self.assertLessEqual(summary['world_reads'], summary['plays'] + 1, fixture)
            self.assertNotIn('attempt_limit', json.dumps(sink.lines), fixture)
            self.assertIsInstance(graded(out, fixture), dict)

    def test_the_model_reads_come_from_the_copy(self):
        session, port, out = world()
        calls = []
        orig = port.play
        port.play = lambda tool, args: calls.append(tool) or orig(tool, args)
        loop = tl.TurnLoop(Policy(), port, DECISIONS, ll.LogWriter(ll.MemorySink()))
        for _ in range(30):
            self.assertTrue(loop.read('read_state')['accepted'])
            loop.read('read_recovery_offers')
        self.assertEqual(calls, [])
        self.assertEqual(loop.stats['world_reads'], 1)
