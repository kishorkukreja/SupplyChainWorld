"""G7: targeted tests of the v0.6 refusal texts for budget, offer window, offer units and the demand cap.

No model is called. A mocked model sends scripted bad actions through the real adapter path (`eval19_v3.run_s01_episode`), the
v0.6 observable runner and world, then the independent checker, replay and leak scan grade the episode. A property test sends
arbitrary quantities straight through the runner's tool interface. v0.6 is NOT edited: where a refusal text is unclear, that is a
finding, written in docs/eval19-3-findings/refusal-text-coverage.md.

Traceability for G7 (criterion: each refusal reason is present, states the rule, and leaks no hidden state):
  budget ...... E2E.test_budget   | PropertyRefusals
  window ...... E2E.test_window_*  | PropertyRefusals
  units ....... E2E.test_units    | PropertyRefusals
  demand cap .. E2E.test_demand_cap
  no hidden state ... E2E.test_every_refusal_is_free_of_hidden_state, PropertyRefusals
"""
import json
import unittest

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
import test_eval19_v2 as t2
from supplychainworld import eval19 as ev1
from supplychainworld import eval19_v3 as ev3
from supplychainworld.agent_runner_v6 import RULES_V6, ObservableRunnerV6, rule_for_reason_v6
from supplychainworld.dynamic_demo_v6 import factory, load_fixtures
from supplychainworld.dynamic_verifier_v6 import OUTCOME_WORDS

FIXTURES = {f['fixture_id']: f for f in load_fixtures()}
MODEL = t2.MODEL

# reason text of the frozen v0.6 world -> (rule id it must map to, words the reason itself must carry)
EXPECT = {
    'budget': ('recovery budget exceeded', 'budget', ('budget',)),
    'window': ('recovery offer window not open, closed or exhausted today', 'offer_window', ('window',)),
    'units': ('quantity exceeds units available for this recovery', 'offer_units', ('units', 'quantity')),
    'demand_cap': ('production exceeds open customer demand', 'demand_cap', ('demand',)),
}

SCRIPTS = {   # name -> (fixture, calls the mocked model sends in order; after the list it only calls advance_day)
    # a premium is charged per unit (expedite 4, alternate 3 on day 1), so 8 expedited units use 32 of the 40: 3 more alternate units pass 40
    'budget': ('s06-warned-delayed-10d', [('commit_recovery', {'choice': 'expedite', 'quantity': 8}),
                                          ('commit_recovery', {'choice': 'alternate', 'quantity': 3})]),
    'units': ('s06-warned-delayed-10d', [('commit_recovery', {'choice': 'expedite', 'quantity': 9})]),
    'window_exhausted': ('s06-warned-delayed-10d', [('commit_recovery', {'choice': 'expedite', 'quantity': 8}),
                                                    ('commit_recovery', {'choice': 'expedite', 'quantity': 1})]),
    'window_closed': ('s06-warned-delayed-10d', [('advance_day', {}), ('advance_day', {}), ('advance_day', {}),
                                                 ('commit_recovery', {'choice': 'alternate', 'quantity': 1})]),
    'demand_cap': ('s06-sudden-5d', [('commit_recovery', {'choice': 'alternate', 'quantity': 3}), ('release_production', {'quantity': 0}),
                                     ('advance_day', {}), ('release_production', {'quantity': 1}), ('advance_day', {}),
                                     ('release_production', {'quantity': 4}), ('advance_day', {}),
                                     ('release_production', {'quantity': 4}), ('advance_day', {}),
                                     ('release_production', {'quantity': 4})]),
}
EXPECTED_KIND = {'budget': 'budget', 'units': 'units', 'window_exhausted': 'window', 'window_closed': 'window',
                 'demand_cap': 'demand_cap'}


class ScriptedCalls:
    def __init__(self, calls):
        self.calls, self.bodies = list(calls), []

    def __call__(self, request):
        self.bodies.append(json.loads(request['body'].decode()))
        call = self.calls.pop(0) if self.calls else ('advance_day', {})
        return t2._reply(*call)


def run_script(name):
    fid, calls = SCRIPTS[name]
    base = ScriptedCalls(calls)
    g = t2.guarded(base, private_strings=list(FIXTURES))
    g.model, g.phase = MODEL, 's01'
    raw = ev3.run_s01_episode(FIXTURES[fid], MODEL, g, sleep=lambda s: None)
    return raw, ev3.grade_s01(FIXTURES[fid], raw), g, base


def shown_to_model(base):
    """Every tool message the model received, parsed."""
    seen = {m['content'] for b in base.bodies for m in b['messages'] if m['role'] == 'tool'}   # the window resends old messages
    return [json.loads(c) for c in sorted(seen)]


class E2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {name: run_script(name) for name in SCRIPTS}

    def _refusal(self, name):
        raw = self.runs[name][0]
        kind = EXPECTED_KIND[name]
        reason = EXPECT[kind][0]
        hits = [a for a in raw['transcript']['attempts'] if a['reason'] == reason]
        self.assertEqual(len(hits), 1, (name, [a['reason'] for a in raw['transcript']['attempts'] if not a['accepted']]))
        return hits[0]

    def test_budget(self):
        a = self._refusal('budget')
        self.assertEqual((a['tool'], a['accepted'], a['category']), ('commit_recovery', False, 'budget'))

    def test_units(self):
        self.assertEqual(self._refusal('units')['tool'], 'commit_recovery')

    def test_window_exhausted(self):
        a = self._refusal('window_exhausted')
        self.assertEqual(a['arguments'], {'choice': 'expedite', 'quantity': 1})

    def test_window_closed(self):
        a = self._refusal('window_closed')
        self.assertEqual(a['day'], 4)                 # the alternate rate card has no row on day 4

    def test_demand_cap(self):
        a = self._refusal('demand_cap')
        self.assertEqual(a['tool'], 'release_production')

    def test_each_refusal_states_the_rule_and_the_rule_sentence_is_in_the_prompt_and_the_tool_description(self):
        tools = ev3.S01_DESCRIPTIONS_V3
        for name in SCRIPTS:
            kind = EXPECTED_KIND[name]
            reason, rule, words = EXPECT[kind]
            a = self._refusal(name)
            self.assertEqual(rule_for_reason_v6(a['reason']), rule, name)
            for w in words:
                self.assertIn(w, a['reason'], name)
            self.assertIn(RULES_V6[rule], ev3.S01_SYSTEM_PROMPT_V3, name)
            self.assertIn(RULES_V6[rule], tools[a['tool']], name)

    def test_a_refusal_changes_nothing_and_still_counts_as_a_call(self):
        for name in SCRIPTS:
            a = self._refusal(name)
            self.assertEqual(a['state_changes'], {}, name)
            self.assertEqual(a['events'] and a['events'][0]['accepted'], False, name)
            self.assertTrue(a['seq'] >= 1)

    def test_the_model_was_shown_the_reason_and_the_numbers_needed_to_correct_the_call(self):
        for name in SCRIPTS:
            kind = EXPECTED_KIND[name]
            reason = EXPECT[kind][0]
            shown = shown_to_model(self.runs[name][3])
            after = [s for s in shown if (s['last_outcome'] or {}).get('reason') == reason]
            self.assertEqual(len(after), 1, name)
            s = after[0]
            self.assertFalse(s['last_outcome']['accepted'])
            if kind in ('budget', 'units', 'window'):
                offers = s['rules']['recovery_offers']
                self.assertIn('budget_remaining', offers)                     # budget: the amount left is visible
                for o in ('expedite', 'alternate'):
                    self.assertIn('rate_card', offers[o])                     # window: the days with a row are visible
                    self.assertIn('today', offers[o])                         # units: max_units today is visible (or None)
            else:
                self.assertIn('open_demand', s['state'])                      # demand cap: both numbers are visible
                self.assertIn('finished_on_hand', s['state'])

    def test_every_refusal_is_free_of_hidden_state(self):
        fixture_words = [w for f in FIXTURES.values() for w in (f['fixture_id'].lower(), f['disruption_class'].lower(),
                                                                str(f['scenario']['scenario_id']).lower())]
        for name, (raw, grade, g, base) in self.runs.items():
            reason = self._refusal(name)['reason'].lower()
            for word in OUTCOME_WORDS + tuple(ev1.PRIVATE_MARKERS) + tuple(fixture_words) + ('delay_outcome', 'delayed_arrival_day'):
                self.assertNotIn(word, reason, name)
            self.assertFalse(any(c.isdigit() for c in reason), name)          # no number rides along in the reason text
            self.assertEqual(grade['observation_leaks'], [], name)
            self.assertEqual(g.leak_flags, [], name)

    def test_the_episodes_still_complete_verified_and_replayed_after_bad_actions(self):
        for name, (raw, grade, _, _) in self.runs.items():
            self.assertEqual(grade['status'], 'complete', name)
            self.assertTrue(grade['verifier_feasible'], (name, grade['hard_violation_codes']))
            self.assertTrue(grade['replay_reproduced'], (name, grade['replay_differences']))
            self.assertGreaterEqual(grade['invalid_actions'], 1, name)


class PropertyRefusals(unittest.TestCase):
    """Arbitrary quantities straight through the runner's tool interface on a day with an alert visible."""

    @settings(max_examples=150)
    @given(st.sampled_from(['expedite', 'alternate']), st.one_of(st.integers(-5, 40), st.integers(-10 ** 12, 10 ** 12)),
           st.integers(0, 3))
    def test_every_refused_recovery_has_a_mapped_stated_rule_and_changes_nothing(self, choice, quantity, advance):
        r = ObservableRunnerV6(factory(FIXTURES['s06-warned-delayed-10d'])())
        r._world.reset()
        r._reset_log()
        for _ in range(advance):
            r.attempt({'tool': 'advance_day', 'arguments': {}})
        before = r._world.snapshot()
        rec = r.attempt({'tool': 'commit_recovery', 'arguments': {'choice': choice, 'quantity': quantity}})
        if rec['accepted']:
            self.assertLessEqual(r._world.snapshot()['incremental_spend'], 40)     # budget never exceeded
            return
        self.assertIsNotNone(rule_for_reason_v6(rec['reason']), rec['reason'])
        self.assertEqual(rec['state_changes'], {})
        self.assertEqual(r._world.snapshot(), before)
        self.assertFalse(any(c.isdigit() for c in rec['reason']))

    @settings(max_examples=100)
    @given(st.integers(-3, 12), st.integers(0, 4))
    def test_every_refused_release_has_a_mapped_stated_rule_and_changes_nothing(self, quantity, advance):
        r = ObservableRunnerV6(factory(FIXTURES['s06-sudden-5d'])())
        r._world.reset()
        r._reset_log()
        for _ in range(advance):
            r.attempt({'tool': 'advance_day', 'arguments': {}})
        before = r._world.snapshot()
        rec = r.attempt({'tool': 'release_production', 'arguments': {'quantity': quantity}})
        if rec['accepted']:
            return
        self.assertIsNotNone(rule_for_reason_v6(rec['reason']), rec['reason'])
        self.assertEqual(r._world.snapshot(), before)

    def test_all_four_target_reasons_are_reachable_through_the_scripts(self):
        reached = {EXPECTED_KIND[n] for n in SCRIPTS}
        self.assertEqual(reached, set(EXPECT))


if __name__ == '__main__':
    unittest.main()
