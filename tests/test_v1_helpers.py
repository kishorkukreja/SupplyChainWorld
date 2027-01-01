"""Skills and sums shown by the manager (spec 4.10 and 4.8). Stand-in models only.

Traceability:
  skills appear only where the decision list says; sums only on the three decisions that use them; neither on a plan turn; off means off ... Placement
  skill files carry no digit and no fixture number; the block is the loaded text, not model text ....... Content (property)
  sums equal the calculators' own numbers on the same view and use only the visible view ............... Sums
  helpers change no rule: the same legal moves, the same checks, the same plays for a policy that ignores the notes  Neutral
  a decision message stays under the size bound with everything on ..................................... Size
  skill file hashes are in the run's configuration ..................................................... Config
"""
import re
import tempfile
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_domain as hd
from supplychainworld import harness_manager as hmg
from supplychainworld import v1_ledger as lg
from supplychainworld import v1_livelog as ll
from supplychainworld import v1_turn_loop as tl
from supplychainworld import world_mcp_v9 as w9
from test_v1_plan import CASES, Planner, events
from test_v1_turn_loop import DECISIONS, CountingPort, behaviour

PROP = settings(max_examples=12, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
SKILLS = hmg.load_skills()
MESSAGE_BOUND = 8000        # characters in one decision message with everything on. PROVISIONAL; the small test's full harness used about twice the context per request


def run(model, fixture='s09-sudden-5d', skills=None, calculators=False, preview=False):
    out = tempfile.mkdtemp(prefix='scw-help-')
    session = w9.WorldSessionV9(w9.fixture_by_id(fixture), out)
    port = CountingPort(session)
    log = ll.MemorySink()
    loop = tl.TurnLoop(model, port, DECISIONS, ll.LogWriter(log), ledger=lg.LedgerWriter(ll.MemorySink()), plan_gate=True, skills=skills, calculators=calculators, preview=preview)
    return loop.run(), port, log


class Recorder(Planner):
    def ask(self, request):
        self.prompts.append((request.decision, request.prompt))
        return super().ask(request)


class Placement(unittest.TestCase):
    def test_skills_only_on_listed_decisions_and_nothing_on_plan_turns(self):
        for fixture in CASES:
            m = Recorder()
            run(m, fixture, skills=SKILLS, calculators=True)
            by_decision = {}
            for did, prompt in m.prompts:
                by_decision.setdefault((did, re.match(r'Day (\d+)', prompt).group(1)), []).append(prompt)
            for (did, _day), prompts in by_decision.items():
                listed = [n for n in (DECISIONS_BY_ID.get(did) or {}).get('skills') or []]
                for i, prompt in enumerate(prompts):
                    if did == 'plan':
                        self.assertNotIn('Notes on method', prompt)
                        self.assertNotIn('Sums from the visible terms', prompt)
                if not listed:
                    self.assertTrue(all('Notes on method' not in p for p in prompts), did)
            self.assertTrue(any('Notes on method' in p for _, p in m.prompts), fixture)

    def test_off_means_off(self):
        m = Recorder()
        summary, _, _ = run(m)
        self.assertTrue(all('Notes on method' not in p and 'Sums from' not in p for _, p in m.prompts))
        self.assertEqual((summary['skill_blocks'], summary['sums_blocks']), (0, 0))


DECISIONS_BY_ID = {d['id']: d for d in DECISIONS['decisions']}


class Content(unittest.TestCase):
    def test_no_digits_and_no_fixture_numbers_in_any_skill(self):
        self.assertEqual(hmg.skill_problems(SKILLS), [])

    def test_the_block_is_exactly_the_loaded_text(self):
        m = Recorder()
        run(m, skills=SKILLS)
        bodies = [SKILLS[n]['body'] for d in DECISIONS['decisions'] for n in d.get('skills') or []]
        blocks = [p for _, p in m.prompts if 'Notes on method' in p]
        self.assertTrue(blocks)
        for b in blocks:
            self.assertTrue(any(body in b for body in bodies))


class Sums(unittest.TestCase):
    def test_sums_equal_the_calculators_on_the_same_view(self):
        for fixture in CASES:
            session = w9.WorldSessionV9(w9.fixture_by_id(fixture), tempfile.mkdtemp())
            loop = tl.TurnLoop(Planner(), CountingPort(session), DECISIONS, ll.LogWriter(ll.MemorySink()), calculators=True)
            view = loop._view()
            text = loop._sums(view)
            ds = hd.domain_state(view)
            for o in ds['orders']:
                if o['status'] == 'open' and o['quantity'] - o['delivered'] - o['cancelled'] > 0:
                    self.assertIn('$%d' % hd.lateness_cost(ds, o['order_id'], 1)['penalty_usd'], text)
            for choice in ('expedite', 'alternate'):
                if ds['offers'][choice]:
                    self.assertIn('$%d a unit' % ds['offers'][choice]['unit_cost'], text)

    @given(st.dictionaries(st.text(max_size=6), st.integers(), max_size=4))
    @PROP
    def test_a_broken_view_gives_no_sums_and_no_crash(self, junk):
        session = w9.WorldSessionV9(w9.fixture_by_id('s09-sudden-5d'), tempfile.mkdtemp())
        loop = tl.TurnLoop(Planner(), CountingPort(session), DECISIONS, ll.LogWriter(ll.MemorySink()), calculators=True)
        self.assertEqual(loop._sums(junk), '')

    def test_the_sums_text_has_no_judgement_words(self):
        m = Recorder()
        run(m, 's09-warned-delayed-10d', calculators=True)
        for _, p in m.prompts:
            if 'Sums from' in p:
                seg = p[p.index('Sums from'):]
                for w in ('should', 'best', 'recommend', 'better', 'worth it'):
                    self.assertNotIn(w, seg.lower())


class Neutral(unittest.TestCase):
    def test_helpers_change_no_play_for_a_policy_that_ignores_them(self):
        for fixture in CASES:
            base = run(Planner(), fixture)
            full = run(Planner(), fixture, skills=SKILLS, calculators=True)
            self.assertEqual(base[1].plays, full[1].plays, fixture)

    @given(st.lists(behaviour, min_size=1, max_size=10), st.sampled_from(CASES))
    @PROP
    def test_records_stay_clean_under_any_model_behaviour(self, answers, fixture):
        from test_v1_turn_loop import Scripted
        _, _, log = run(Scripted([{'move': 'plan', 'text': 'watch'}] + answers), fixture, skills=SKILLS, calculators=True, preview=True)
        self.assertEqual(ll.audit(log.lines), [])


class Size(unittest.TestCase):
    def test_no_decision_message_passes_the_bound_with_everything_on(self):
        for fixture in CASES:
            summary, _, _ = run(Planner(), fixture, skills=SKILLS, calculators=True, preview=True)
            self.assertLess(summary['max_prompt_chars'], MESSAGE_BOUND, fixture)


class Config(unittest.TestCase):
    def test_skill_hashes_are_in_the_stage_config(self):
        cfg = hmg.build_stage4_config({'manager': 'on', 'plan': 'off', 'skills': 'on', 'state_record': 'on'})
        blob = repr(cfg)
        for name, s in SKILLS.items():
            self.assertIn(s['sha256'], blob, name)


if __name__ == '__main__':
    unittest.main()
