"""Tests for the v0.7 text layer `eval19_v4` (G2: final-day scorecard clarity). No network, no key, mocked transports only.

Order of evidence (CLAUDE.md): property tests, fuzz tests, end-to-end through the real runner, then a few pinned examples.
Traceability for G2 (criterion: the model is told on the final day how to finish and where the scorecard comes from):
  rules sentence ........ PropertyFinalDayText.test_rules_prompt_and_descriptions_state_the_way_forward_for_every_fixture
  tool description ...... same test (read_scorecard and advance_day descriptions)
  refusal reason ........ PropertyFinalDayText.test_the_scorecard_refusal_states_the_way_forward / E2E test
  no hidden params ...... NoLeakNewText
"""
import json
import unittest

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
import test_eval19_v2 as t2
from supplychainworld import eval19 as ev1
from supplychainworld import eval19_v3 as ev3
from supplychainworld import eval19_v4 as ev4
from supplychainworld.agent_runner_v6 import ObservableRunnerV6
from supplychainworld.dynamic_demo_v6 import factory, load_fixtures
from supplychainworld.dynamic_verifier_v6 import OUTCOME_WORDS

FIXTURES = {f['fixture_id']: f for f in load_fixtures()}
MODEL = t2.MODEL
WAY = ('advance_day', 'scorecard is available after')


def _has_way_forward(text):
    low = text.lower()
    return all(w in low for w in WAY)


def tools_for(fid):
    defs = ObservableRunnerV6(factory(FIXTURES[fid])()).tool_definitions()
    return {t['function']['name']: t['function']['description'] for t in ev4.s01_tools(defs)}


class PropertyFinalDayText(unittest.TestCase):
    @given(st.sampled_from(sorted(FIXTURES)))
    def test_rules_prompt_and_descriptions_state_the_way_forward_for_every_fixture(self, fid):
        tools = tools_for(fid)
        self.assertTrue(_has_way_forward(ev4.S01_SYSTEM_PROMPT_V4))
        self.assertTrue(_has_way_forward(ev4.RULES_V7['final_day']))
        self.assertTrue(_has_way_forward(ev4.RULES_V7['scorecard_late']))
        self.assertTrue(_has_way_forward(tools['read_scorecard']))
        self.assertTrue(_has_way_forward(tools['advance_day']))
        # every other rule sentence of v0.6 is still in the prompt
        for key, sentence in ev3.RULES_V6.items():
            if key != 'scorecard_late':
                self.assertIn(sentence, ev4.S01_SYSTEM_PROMPT_V4, key)

    @given(st.sampled_from(sorted(FIXTURES)), st.booleans())
    def test_the_scorecard_refusal_states_the_way_forward(self, fid, final):
        obs = {'clock': {'is_final_day': final, 'phase': 'action', 'current_day': 1, 'horizon_days': FIXTURES[fid]['horizon_days']},
               'last_outcome': {'tool': 'read_scorecard', 'accepted': False, 'category': 'unavailable',
                                'reason': 'scorecard requires completed episode'}}
        out = ev4.improve_observation(obs)
        self.assertTrue(_has_way_forward(out['last_outcome']['reason']))
        self.assertIn('not complete', out['last_outcome']['reason'])
        self.assertEqual(obs['last_outcome']['reason'], 'scorecard requires completed episode')   # input not mutated

    @given(st.text(max_size=200))
    def test_every_other_reason_is_returned_unchanged(self, reason):
        if ev4.FRAMEWORK_REASON in reason:
            reason = reason.replace(ev4.FRAMEWORK_REASON, '')
        self.assertEqual(ev4.improve_reason(reason), reason)
        self.assertEqual(ev4.improve_reason(reason, final_day=True), reason)

    @given(st.text(max_size=50), st.text(max_size=50), st.booleans())
    def test_a_reason_that_contains_the_frozen_text_is_replaced_whole(self, a, b, final):
        got = ev4.improve_reason(a + ev4.FRAMEWORK_REASON + b, final_day=final)
        self.assertTrue(_has_way_forward(got))
        self.assertNotIn(ev4.FRAMEWORK_REASON, got)

    @given(st.sampled_from(sorted(FIXTURES)), st.integers(1, 10))
    def test_the_next_step_line_appears_only_on_the_final_day(self, fid, day):
        h = FIXTURES[fid]['horizon_days']
        day = min(day, h)
        obs = {'clock': {'current_day': day, 'horizon_days': h, 'phase': 'action', 'is_final_day': day == h},
               'last_outcome': None, 'state': {}, 'rules': {}}
        out = ev4.improve_observation(obs)
        self.assertEqual('next_step' in out['clock'], day == h)
        if day == h:
            self.assertTrue(_has_way_forward(out['clock']['next_step']))
        self.assertNotIn('next_step', obs['clock'])

    def test_a_complete_episode_gets_no_final_day_line(self):
        out = ev4.improve_observation({'clock': {'is_final_day': True, 'phase': 'complete'}, 'last_outcome': None})
        self.assertNotIn('next_step', out['clock'])


class FuzzNewText(unittest.TestCase):
    ODD = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=True) | st.text(max_size=30),
                       lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=8), c, max_size=4), max_leaves=12)

    @settings(max_examples=200)
    @given(ODD)
    def test_improve_observation_never_crashes_on_odd_input(self, obs):
        if not isinstance(obs, dict):
            obs = {'clock': obs, 'last_outcome': obs}
        out = ev4.improve_observation(obs)
        self.assertIsInstance(out, dict)

    @given(st.one_of(st.none(), st.integers(), st.lists(st.integers()), st.dictionaries(st.text(), st.integers())))
    def test_improve_reason_leaves_non_strings_alone(self, reason):
        self.assertEqual(ev4.improve_reason(reason), reason)

    def test_unicode_and_huge_reasons(self):
        big = 'x' * 1_000_000
        self.assertEqual(ev4.improve_reason(big), big)
        self.assertTrue(_has_way_forward(ev4.improve_reason('é中 ' + ev4.FRAMEWORK_REASON + ' \U0001f600' + big)))


class NoLeakNewText(unittest.TestCase):
    def _new_text(self):
        return ' '.join([ev4.S01_SYSTEM_PROMPT_V4, ev4.FINAL_DAY_WAY_FORWARD, ev4.SCORECARD_RULE_V7, ev4.SCORECARD_REFUSAL_V7,
                         ev4.SCORECARD_REFUSAL_EARLY, ev4.FINAL_DAY_NEXT_STEP, json.dumps(ev4.S01_DESCRIPTIONS_V4)]).lower()

    def test_no_outcome_word_private_marker_or_hidden_parameter_in_any_new_text(self):
        blob = self._new_text()
        for word in OUTCOME_WORDS:
            self.assertNotIn(word, blob)
        for marker in ev1.PRIVATE_MARKERS:
            self.assertNotIn(marker, blob)
        for fid, f in FIXTURES.items():
            self.assertNotIn(fid.lower(), blob)
            self.assertNotIn(f['disruption_class'].lower(), blob)
            self.assertNotIn(str(f['scenario']['scenario_id']).lower(), blob)
            for hidden in ('delay_outcome', 'delayed_arrival_day', 'signal_level'):
                self.assertNotIn(hidden, blob)

    def test_the_new_sentences_contain_no_digits_so_no_numeric_scenario_value_can_ride_along(self):
        for text in (ev4.FINAL_DAY_WAY_FORWARD, ev4.SCORECARD_RULE_V7, ev4.SCORECARD_REFUSAL_V7, ev4.SCORECARD_REFUSAL_EARLY,
                     ev4.FINAL_DAY_NEXT_STEP):
            self.assertFalse(any(c.isdigit() for c in text), text)

    def test_no_em_dash_in_the_new_text(self):
        self.assertNotIn('—', self._new_text())


class FinalDayScorecardModel:
    """Mocked model: plays the combo policy, but on each episode's final day first calls read_scorecard, then follows the policy."""

    def __init__(self, policy='combo_on_alert'):
        self.inner, self.asked, self.bodies = t2.PolicyModel(policy), set(), []

    def __call__(self, request):
        body = json.loads(request['body'].decode())
        self.bodies.append(body)
        msgs = body['messages']
        initial = msgs[1]['content']
        last = next((json.loads(m['content']) for m in reversed(msgs) if m['role'] == 'tool'), None)
        obs = last if last is not None else json.loads(initial.split('Initial observation: ', 1)[1])['observation']
        if obs['clock']['is_final_day'] and obs['clock']['phase'] == 'action' and (body['model'], initial) not in self.asked:
            self.asked.add((body['model'], initial))
            return t2._reply('read_scorecard', {})
        return self.inner(request)


class EndToEndFinalDay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {}
        for fid, fx in FIXTURES.items():
            base = FinalDayScorecardModel()
            g = t2.guarded(base, private_strings=list(FIXTURES))
            g.model, g.phase = MODEL, 's01'
            raw = ev4.run_s01_episode(fx, MODEL, g, sleep=lambda s: None)
            cls.runs[fid] = (raw, ev3.grade_s01(fx, raw), g, base)

    def test_every_episode_reads_the_scorecard_on_the_final_day_then_finishes_and_is_verified(self):
        for fid, (raw, grade, g, _) in self.runs.items():
            t = raw['transcript']
            self.assertEqual(t['status'], 'complete', fid)
            self.assertTrue(grade['verifier_feasible'], (fid, grade['hard_violation_codes']))
            self.assertTrue(grade['replay_reproduced'], (fid, grade['replay_differences']))
            self.assertEqual(grade['observation_leaks'], [], fid)
            self.assertEqual(g.leak_flags, [], fid)
            sc = [a for a in t['attempts'] if a['tool'] == 'read_scorecard']
            self.assertEqual(len(sc), 1, fid)
            self.assertFalse(sc[0]['accepted'])
            self.assertEqual(sc[0]['day'], t['horizon_days'])
            self.assertEqual(t['attempts'][-1]['tool'], 'advance_day')
            self.assertTrue(t['attempts'][-1]['accepted'])

    def test_the_model_was_shown_the_improved_refusal_while_the_transcript_keeps_the_runner_reason(self):
        for fid, (raw, _, _, base) in self.runs.items():
            sc = next(a for a in raw['transcript']['attempts'] if a['tool'] == 'read_scorecard')
            self.assertEqual(sc['reason'], ev4.FRAMEWORK_REASON)          # runner and transcript unchanged
            shown = [json.loads(m['content']) for b in base.bodies for m in b['messages'] if m['role'] == 'tool']
            refused = [s for s in shown if s['last_outcome'] and s['last_outcome']['tool'] == 'read_scorecard']
            self.assertTrue(refused, fid)
            for s in refused:
                self.assertTrue(_has_way_forward(s['last_outcome']['reason']), fid)
                self.assertTrue(s['clock']['is_final_day'])
                self.assertTrue(_has_way_forward(s['clock']['next_step']))

    def test_the_prompt_and_tool_descriptions_sent_to_the_model_carry_the_way_forward(self):
        for fid, (_, _, _, base) in self.runs.items():
            first = base.bodies[0]
            self.assertTrue(_has_way_forward(first['messages'][0]['content']))
            desc = {t['function']['name']: t['function']['description'] for t in first['tools']}
            self.assertTrue(_has_way_forward(desc['read_scorecard']))
            self.assertTrue(_has_way_forward(desc['advance_day']))

    def test_what_the_model_saw_matches_the_recorded_observations_for_the_leak_scan(self):
        for fid, (raw, _, _, base) in self.runs.items():
            texts = [m['content'] for b in base.bodies for m in b['messages'] if m['role'] == 'tool']
            recorded = [o['last_outcome'] for o in raw['observed'] if o['last_outcome'] and o['last_outcome']['tool'] == 'read_scorecard']
            self.assertTrue(recorded)
            for r in recorded:
                self.assertTrue(_has_way_forward(r['reason']))
                self.assertTrue(any(r['reason'] in t for t in texts) or r['reason'].replace('"', '\\"') in ''.join(texts))

    def test_the_manifest_names_the_new_text_layer_and_the_frozen_runner_is_unchanged(self):
        raw = next(iter(self.runs.values()))[0]
        self.assertEqual(raw['manifest']['harness_version'], ev4.EVAL_SCHEMA)
        self.assertIn('tool-result layer', raw['manifest']['text_layer'])
        self.assertEqual(raw['transcript']['schema'], 'dyn06-transcript-6')


class PinnedExamples(unittest.TestCase):
    def test_the_frozen_v06_texts_are_untouched(self):
        self.assertEqual(ev3.RULES_V6['scorecard_late'], 'The scorecard can be read only once the episode is complete.')
        self.assertNotIn('advance_day to finish', ev3.S01_SYSTEM_PROMPT_V3)

    def test_the_exact_refusal_text(self):
        self.assertEqual(ev4.improve_reason('scorecard requires completed episode', final_day=True), ev4.SCORECARD_REFUSAL_V7)


if __name__ == '__main__':
    unittest.main()
