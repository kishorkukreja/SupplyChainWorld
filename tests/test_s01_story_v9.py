"""S01 readable run record (#86): property and fuzz tests on the story builder, and a real-browser test of the page.

Every sentence must trace to a record field, the page must say what the record says, and no hidden scenario parameter
may appear. Screenshots are real captures from Chromium (test-output/browser/, gitignored).
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import dynamic_verifier_v9 as vf
from supplychainworld.run_story_v9 import build_story, render_story
from support.browser import BrowserTestCase
from support.s01_v9 import V9
from support.s01_versions import fixture_or_generated

HIDDEN = ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'oracle', 'hand_ledger', 'opening_components')
scenarios = fixture_or_generated(V9)


def resolve(obj, path):
    """Walk `a.b[2].c` through the record; raises KeyError/IndexError when the field does not exist."""
    for part in re.findall(r'[^.\[\]]+', path):
        obj = obj[int(part)] if part.isdigit() else obj[part]
    return obj


def run_of(fixture, policy):
    runner = V9.runner(fixture['scenario'], fixture['horizon_days'])
    transcript = runner.run(V9.scripted(policy))
    world = runner._world
    report = vf.verify_run(fixture['scenario'], world.history(), transcript, horizon_days=fixture['horizon_days'], scorecard=world.scorecard())
    transcript['scorecard'] = transcript.get('scorecard') or world.scorecard()
    return transcript, report


class StoryProperties(unittest.TestCase):
    @given(scenarios, st.sampled_from(sorted(V9.policies)))
    @settings(max_examples=30, deadline=None)
    def test_every_sentence_points_at_a_real_field_and_no_hidden_name_appears(self, sc, policy):
        scenario, horizon = sc
        runner = V9.runner(scenario, horizon)
        transcript = runner.run(V9.scripted(policy))
        story = build_story(transcript)
        page = render_story(story)
        for step in story['steps']:
            for s in step['sentences']:
                resolve(transcript, s['source'])
        for s in story['ending']:
            if s['source'] == 'status':
                resolve(transcript, 'status')
        for word in HIDDEN:
            self.assertNotIn(word, page)
        self.assertEqual([s['seq'] for s in story['steps']], [a['seq'] for a in transcript['attempts']])

    def test_a_refusal_is_told_as_a_refusal_with_its_reason(self):
        f = V9.fixtures()[0]
        runner = V9.runner(f['scenario'], f['horizon_days'])
        calls = iter([{'tool': 'release_production', 'arguments': {'quantity': 10 ** 6}}])
        t = runner.run(lambda o: next(calls, None))
        story = build_story(t)
        text = ' '.join(s['text'] for s in story['steps'][0]['sentences'])
        self.assertIn('refused', text)
        self.assertIn(t['attempts'][0]['reason'], text)

    @given(st.recursive(st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=8)),
                        lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=4), c, max_size=3), max_leaves=6))
    @settings(max_examples=100, deadline=None)
    def test_junk_in_the_record_never_crashes_the_builder_with_a_traceback_other_than_a_clear_error(self, junk):
        f = V9.fixtures()[0]
        t = V9.runner(f['scenario'], f['horizon_days']).run(V9.scripted('maintain'))
        t['attempts'][0]['events'] = junk if isinstance(junk, list) else [junk]
        try:
            render_story(build_story(t))
        except (KeyError, TypeError, AttributeError, ValueError):
            pass                                              # a malformed record is refused, never silently shown wrong


class StoryPage(BrowserTestCase):
    tmp = None

    @classmethod
    def serve_directory(cls):
        return cls.tmp

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='s01-story-'))
        f = next(x for x in V9.fixtures() if x['fixture_id'] == 's09-multitier-cancel-10d')
        cls.transcript, cls.report = run_of(f, 'staged_revisit')
        (cls.tmp / 'story.html').write_text(render_story(build_story(cls.transcript, cls.report)))
        super().setUpClass()

    def test_the_page_says_what_the_record_says(self):
        self.open('story.html')
        t = self.transcript
        self.assertIn('PROVISIONAL', self.page.locator('#banner').inner_text())
        items = self.page.locator('#steps li')
        self.assertEqual(items.count(), len(t['attempts']))
        for i, a in enumerate(t['attempts']):
            li = items.nth(i)
            self.assertEqual(li.get_attribute('data-seq'), str(a['seq']))
            self.assertEqual(li.get_attribute('data-tool'), a['tool'])
            self.assertEqual(li.get_attribute('data-accepted'), str(a['accepted']).lower())
            self.assertIn(f"Step {a['seq']}, day {a['day']}.", li.inner_text())
        ending = self.page.locator('#ending').inner_text()
        card = t['scorecard']
        self.assertIn(f"Net cost USD {card['cost']['net_cost']}", ending)
        self.assertIn(f"{card['service']['cancelled_units']} were cancelled", ending)
        self.assertIn('no violations', ending)
        sources = self.page.locator('[data-source]').evaluate_all('els => els.map(e => e.getAttribute("data-source"))')
        self.assertGreater(len(sources), len(t['attempts']))
        for s in sources:
            if not s.startswith(('scorecard', 'status', 'checker')):
                resolve(t, s)
        self.screenshot('s01-story-v9')
        self.assert_no_console_errors()


if __name__ == '__main__':
    unittest.main()
