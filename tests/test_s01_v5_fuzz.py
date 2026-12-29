"""Fuzz tests for S01 v0.5: malformed and adversarial input to the tool runner, the scenario id and the leak scan.

Assert: no crash, clean rejection, state unchanged, no outcome class and no hidden field in anything the agent is told,
and every refusal reason maps to a stated rule (so a refusal can never be an unexplained rule).
"""
import json
import unittest
from copy import deepcopy

from hypothesis import example, given, strategies as st

import support  # noqa: F401
from support import fuzz
from support.s01v5 import FIXTURES

from supplychainworld import dynamic_demo_v5 as demo
from supplychainworld import dynamic_verifier_v5 as dv5
from supplychainworld.agent_runner_v5 import ObservableRunnerV5, rule_for_reason
from supplychainworld.dynamic_v5 import ScenarioV5

HIDDEN_KEYS = ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'opening_components')
FIXTURE = FIXTURES['s05-warned-delayed-10d']


def new_runner():
    return ObservableRunnerV5(demo.factory(FIXTURE)())


def told_text(record, echoed=()):
    return json.dumps(without_own_echo({k: record[k] for k in ('reason', 'result', 'category')}, echoed)).lower()


def caller_words(calls):
    """Every string the CALLER sent (a tool name, an argument name or value, an action id) that contains an outcome word.

    The runner repeats the caller's own text back in a refusal (`last_outcome.tool`, `last_outcome.reason`). That is an echo of
    what the caller typed, not a leak, and it is the only thing masked (issue #117)."""
    out = set()

    def walk(o, depth=0):
        if depth > 8:
            return
        if isinstance(o, str):
            if any(w in o.lower() for w in dv5.OUTCOME_WORDS):
                out.add(o)
        elif isinstance(o, dict):
            for k, v in o.items():
                walk(k, depth + 1)
                walk(v, depth + 1)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v, depth + 1)
    for c in calls:
        walk(c)
    return out


def without_own_echo(node, echoed):
    """A copy of `node` with the caller's own strings cut out of its text values (longest first). Nothing else is changed."""
    if isinstance(node, str):
        for e in sorted(echoed, key=len, reverse=True):
            node = node.replace(e, '')
        return node
    if isinstance(node, dict):
        return {k: without_own_echo(v, echoed) for k, v in node.items()}
    if isinstance(node, list):
        return [without_own_echo(v, echoed) for v in node]
    return node


def scan_view(view, echoed=()):
    """The leak scan of one attempt's view. Only `last_outcome.tool` and `last_outcome.reason` have the caller's echo cut out."""
    last = view['last_outcome']
    if isinstance(last, dict):
        last = dict(last, **{f: without_own_echo(last[f], echoed) for f in ('tool', 'reason') if isinstance(last.get(f), str)})
    return dv5.check_observations_for_leaks(FIXTURE['scenario'], [{'state': view['state'], 'rules': view['rules'], 'last_outcome': last}])


SAVED_EXAMPLE = [{'tool': ''}] * 11 + [{'tool': 'warned'}, {'tool': ''}]       # the example CI saved on PR #116 (issue #117)


class RunnerFuzz(unittest.TestCase):
    @given(fuzz.malformed_tool_calls())
    @example({'tool': 'commit_recovery', 'arguments': {'warned': 1}})                 # the echo in `reason` (issue #117)
    def test_malformed_calls_are_rejected_state_unchanged_and_explained_by_a_rule(self, call):
        runner = new_runner()
        before = runner._world.snapshot()
        record = runner.attempt(call)
        self.assertFalse(record['accepted'], record['reason'])
        self.assertEqual(runner._world.snapshot(), before)
        self.assertIsNotNone(rule_for_reason(record['reason']), record['reason'])
        text = told_text(record)
        for key in HIDDEN_KEYS:
            self.assertNotIn(key, text)
        text = told_text(record, caller_words([call]))        # the caller's own outcome-word text, echoed back, is not a leak (#117)
        for word in dv5.OUTCOME_WORDS:
            self.assertNotIn(word, text)

    @given(st.lists(st.one_of(fuzz.malformed_tool_calls(), fuzz.json_blobs), max_size=30))
    @example(SAVED_EXAMPLE)                                                            # always run, not left to the example database
    def test_stream_of_garbage_never_crashes_and_never_moves_the_world(self, calls):
        runner = new_runner()
        before = runner._world.snapshot()
        for call in calls:
            runner.attempt(call)
        self.assertEqual(runner._world.snapshot(), before)
        json.dumps(runner.transcript())
        # The agent-visible view never shows the outcome class or the hidden plan, whatever was sent.
        echoed = caller_words(calls)
        for a in runner.transcript()['attempts']:
            self.assertEqual(scan_view(a['view_before'], echoed), [])

    @given(st.lists(fuzz.valid_call_sequences(max_len=20), min_size=1, max_size=1))
    def test_well_formed_sequences_leave_every_observation_clean_and_every_refusal_explained(self, seqs):
        runner = new_runner()
        it = iter(seqs[0])
        t = runner.run(lambda view: next(it, None) or (
            {'tool': 'advance_day', 'arguments': {}} if view['state']['phase'] != 'complete' else None))
        self.assertEqual(dv5.check_observations_for_leaks(
            FIXTURE['scenario'], [{'state': a['view_before']['state'], 'rules': a['view_before']['rules'],
                                   'last_outcome': a['view_before']['last_outcome']} for a in t['attempts']]), [])
        for a in t['attempts']:
            if not a['accepted']:
                self.assertIsNotNone(rule_for_reason(a['reason']), a['reason'])


class CallerEchoIsNotALeak(unittest.TestCase):
    """Issue #117. A call whose tool or argument name is an outcome word is refused, the world does not move, and the word shows up
    in the next view only because the runner repeats the caller's text. The scan is still sharp for everything else."""

    SAVED = SAVED_EXAMPLE

    def run_calls(self, calls):
        runner = new_runner()
        before = runner._world.snapshot()
        records = [runner.attempt(c) for c in calls]
        self.assertEqual(runner._world.snapshot(), before)
        return runner, records

    def test_the_saved_example_is_refused_and_the_world_does_not_move(self):
        runner, records = self.run_calls(self.SAVED)
        self.assertFalse(any(r['accepted'] for r in records))
        self.assertEqual(records[11]['reason'], 'unknown tool')

    def test_without_the_mask_the_scan_still_flags_the_echo_and_only_in_last_outcome(self):
        runner, _ = self.run_calls(self.SAVED)
        views = [a['view_before'] for a in runner.transcript()['attempts']]
        raw = dv5.check_observations_for_leaks(FIXTURE['scenario'], [{'state': views[12]['state'], 'rules': views[12]['rules'],
                                                                      'last_outcome': views[12]['last_outcome']}])
        self.assertEqual(raw, ["observation 0: outcome wording 'warned' before the firm notice"])
        no_echo = dv5.check_observations_for_leaks(FIXTURE['scenario'], [{'state': views[12]['state'], 'rules': views[12]['rules'],
                                                                           'last_outcome': None}])
        self.assertEqual(no_echo, [])                                             # state and rules are clean: the word was only the echo
        self.assertEqual(views[12]['last_outcome']['tool'], 'warned')

    def test_the_masked_scan_is_clean_for_the_saved_example(self):
        runner, _ = self.run_calls(self.SAVED)
        echoed = caller_words(self.SAVED)
        self.assertEqual(echoed, {'warned'})
        for a in runner.transcript()['attempts']:
            self.assertEqual(scan_view(a['view_before'], echoed), [])

    def test_an_argument_name_that_is_an_outcome_word_is_masked_the_same_way(self):
        calls = [{'tool': 'commit_recovery', 'arguments': {'warned': 1}}, {'tool': 'read_state', 'arguments': {}}]
        runner, records = self.run_calls(calls)
        self.assertFalse(records[0]['accepted'])
        echoed = caller_words(calls)
        views = [a['view_before'] for a in runner.transcript()['attempts']]
        self.assertIn('warned', views[1]['last_outcome']['reason'])                  # it is there, as an echo
        self.assertTrue(dv5.check_observations_for_leaks(FIXTURE['scenario'], [{'state': views[1]['state'], 'rules': views[1]['rules'],
                                                                                'last_outcome': views[1]['last_outcome']}]))
        self.assertEqual(scan_view(views[1], echoed), [])
        self.assertEqual(told_text(records[0], echoed).count('warned'), 0)

    @given(st.sampled_from(dv5.OUTCOME_WORDS), st.sampled_from(['', 'x', 'get_']), st.sampled_from(['', '_y']))
    def test_any_outcome_word_as_a_tool_or_argument_name_is_refused_and_masked_clean(self, word, pre, post):
        name = pre + word + post
        calls = [{'tool': name}, {'tool': 'commit_recovery', 'arguments': {name: 1}}, {'tool': 'read_state', 'arguments': {}}]
        runner, records = self.run_calls(calls)
        self.assertFalse(any(r['accepted'] for r in records[:2]))
        echoed = caller_words(calls)
        for a in runner.transcript()['attempts']:
            self.assertEqual(scan_view(a['view_before'], echoed), [])

    def planted(self, where, text, calls=()):
        calls = list(calls) or [{'tool': 'nope'}]                # a refused call first, so the next view has a last_outcome to plant in
        runner, _ = self.run_calls(calls + [{'tool': 'read_state', 'arguments': {}}])
        view = deepcopy(runner.transcript()['attempts'][-1]['view_before'])
        node = view
        for key in where[:-1]:
            node = node[key]
        node[where[-1]] = text
        return scan_view(view, caller_words(calls))

    def test_a_planted_real_leak_is_still_caught_wherever_it_is(self):
        for where in (('state', 'some_note'), ('rules', 'some_note')):
            self.assertTrue(self.planted(where, 'this supplier is delayed'), where)
            self.assertTrue(self.planted(where, 'delay_confirmed'), where)
        for field in ('category', 'accepted', 'seq', 'extra'):
            self.assertTrue(self.planted(('last_outcome', field), 'the outcome is warned'), field)

    def test_a_leak_in_the_echo_fields_is_caught_unless_the_caller_typed_it(self):
        self.assertTrue(self.planted(('last_outcome', 'reason'), 'the outcome is warned'))                 # nobody sent it
        self.assertTrue(self.planted(('last_outcome', 'tool'), 'warned'))
        sent = [{'tool': 'warned'}]
        self.assertTrue(self.planted(('last_outcome', 'reason'), 'the outcome is sudden', calls=sent))      # caller typed a different word
        self.assertTrue(self.planted(('last_outcome', 'reason'), 'unknown tool; the delay is confirmed delayed', calls=sent))

    def test_the_mask_removes_only_what_the_caller_typed(self):
        self.assertEqual(without_own_echo({'a': 'x warned y', 'b': ['warned', 'delayed']}, {'warned'}), {'a': 'x  y', 'b': ['', 'delayed']})
        self.assertEqual(caller_words([{'tool': 'plain', 'arguments': {'k': 'v'}}, None, 5, 'x']), set())
        self.assertEqual(caller_words([{'tool': 'Warned', 'arguments': {'sudden': ['no delay']}}]), {'Warned', 'sudden', 'no delay'})


class ScenarioIdFuzz(unittest.TestCase):
    @given(fuzz.json_blobs)
    def test_any_junk_scenario_id_is_refused_cleanly(self, junk):
        with self.assertRaises(ValueError):
            ScenarioV5(**dict(FIXTURE['scenario'], scenario_id=junk))

    @given(st.sampled_from(sorted(FIXTURE['scenario'])), fuzz.json_blobs)
    def test_junk_in_any_field_is_a_clean_refusal_or_a_consistent_scenario(self, key, junk):
        sc = dict(FIXTURE['scenario'])
        sc[key] = junk
        try:
            s = ScenarioV5(**sc)
        except (ValueError, TypeError):
            return                                   # refused cleanly
        # Accepted only when the label still matches its visible parameters.
        self.assertEqual(s.scenario_id, dv5.expected_label(s.to_dict()))


class LeakScanFuzz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t = new_runner().run(lambda v: None)
        cls.obs = [{'state': t['initial']['view']['state'], 'rules': t['initial']['view']['rules'],
                    'last_outcome': t['initial']['view']['last_outcome']}]

    @given(st.lists(fuzz.json_blobs, max_size=4))
    def test_garbage_observations_never_crash_and_are_never_reported_clean(self, blobs):
        out = dv5.check_observations_for_leaks(FIXTURE['scenario'], blobs)
        self.assertIsInstance(out, list)
        if blobs:
            self.assertTrue(out)

    @given(st.data())
    def test_damaged_real_observations_never_crash_and_a_changed_id_is_always_found(self, data):
        obs = deepcopy(self.obs)
        kind = data.draw(st.sampled_from(['drop_state_key', 'new_id', 'blob']))
        if kind == 'drop_state_key':
            del obs[0]['state'][data.draw(st.sampled_from(sorted(obs[0]['state'])))]
        elif kind == 'new_id':
            obs[0]['state']['scenario_id'] = data.draw(st.text(max_size=20).filter(lambda x: x != FIXTURE['scenario']['scenario_id']))
        else:
            obs[0]['rules'] = data.draw(fuzz.json_blobs)
        out = dv5.check_observations_for_leaks(FIXTURE['scenario'], obs)
        self.assertIsInstance(out, list)
        if kind == 'new_id':
            self.assertTrue(any('opaque' in x for x in out), out)


if __name__ == '__main__':
    unittest.main()
