"""Issue #129: a provider rate limit (HTTP 429) is not a test of the model.

The first live run excluded a free model whose every request was answered 429, and labelled it "no tool calling" with `provider_stopped`
false. These tests pin the correct label, the wait-and-retry before a model is set aside, and the wording "not tested" in the result."""
import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from test_harness_bare_run import Base, Fake, FREE, GOOD_PROBE, ROOT, SARVAM, make_run, queue_of
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_run as run

LIMITED = dict(GOOD_PROBE, accepted_actions=0, completed=False, feasible=False, replay=False, provider_limited=True)
FAST = dict(sleep=lambda s: None)


class TheVerdict(unittest.TestCase):
    def test_a_rate_limited_probe_with_no_action_is_not_tested_not_failed(self):
        verdict, reasons = bc.probe_verdict(LIMITED, 'openrouter')
        self.assertEqual(verdict, 'not_tested')
        self.assertIn('rate-limited', reasons[0])

    def test_without_the_limit_the_same_facts_keep_their_old_verdicts(self):
        self.assertEqual(bc.probe_verdict(dict(LIMITED, provider_limited=False), 'openrouter')[0], 'retry_translated')
        self.assertEqual(bc.probe_verdict(dict(LIMITED, provider_limited=False), 'sarvam')[0], 'exclude')
        facts = {k: v for k, v in LIMITED.items() if k != 'provider_limited'}               # a record from before this field existed
        self.assertEqual(bc.probe_verdict(facts, 'openrouter')[0], 'retry_translated')

    def test_a_limit_never_hides_a_leak_or_a_harness_error_or_real_actions(self):
        self.assertNotEqual(bc.probe_verdict(dict(LIMITED, leaks=1), 'openrouter')[0], 'not_tested')
        self.assertNotEqual(bc.probe_verdict(dict(LIMITED, harness_error=True), 'openrouter')[0], 'not_tested')
        self.assertNotEqual(bc.probe_verdict(dict(LIMITED, accepted_actions=2), 'openrouter')[0], 'not_tested')

    @settings(max_examples=200, derandomize=True, suppress_health_check=list(HealthCheck), deadline=None)
    @given(st.integers(0, 12), st.booleans(), st.booleans(), st.booleans(), st.integers(0, 2), st.sampled_from(['openrouter', 'sarvam']))
    def test_not_tested_only_ever_means_limited_with_no_action_and_nothing_else_wrong(self, acts, limited, leak, herr, refused, provider):
        facts = dict(GOOD_PROBE, accepted_actions=acts, provider_limited=limited, leaks=int(leak), harness_error=herr, refused_by_shim=refused,
                     completed=acts >= 3)
        verdict, _ = bc.probe_verdict(facts, provider)
        if verdict == 'not_tested':
            self.assertTrue(limited and acts == 0 and not leak and not herr)
        if limited and acts == 0 and not leak and not herr:
            self.assertEqual(verdict, 'not_tested')


class TheWaitAndRetry(Base):
    def limited_for(self, model, times):
        n = {'k': 0}

        def patch(step, translation, result):
            if step['kind'] == 'probe' and step['model'] == model and n['k'] < times:
                n['k'] += 1
                result['probe'] = dict(LIMITED)
        return patch

    def state(self):
        return json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, self.claim()['run_id'])))

    def test_a_model_limited_twice_and_then_answering_is_tested_and_runs_its_episodes(self):
        waits = []
        fake = Fake(self.repo, patch=self.limited_for(FREE[0], 2))
        make_run(self.env, self.repo, fake, queue=queue_of(FREE[0]), sleep=waits.append).run()
        self.assertEqual(waits, [300, 900])
        self.assertEqual([c[1] for c in fake.calls].count('probe'), 3)
        self.assertEqual([c[1] for c in fake.calls].count('episode'), 10)
        self.assertNotIn(FREE[0], self.state()['excluded'])
        probes = [r for r in json.loads('[%s]' % ','.join(self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, self.claim()['run_id'])).splitlines()))
                  if r['kind'] == 'probe']
        self.assertEqual([r['verdict'] for r in probes], ['not_tested', 'not_tested', 'pass'])
        self.assertEqual([r.get('attempt') for r in probes], [None, 2, 3])

    def test_a_model_limited_every_time_is_set_aside_as_not_tested_and_nobody_takes_its_place(self):
        waits = []
        fake = Fake(self.repo, patch=self.limited_for(FREE[0], 99))
        make_run(self.env, self.repo, fake, queue=queue_of(FREE[0], FREE[1]), sleep=waits.append).run()
        self.assertEqual(waits, [300, 900, 1800])
        self.assertEqual([c for c in fake.calls if c[0] == FREE[0]].__len__(), 4)            # four probes, no translated retry, no episodes
        self.assertTrue(all(c[3] is None for c in fake.calls if c[0] == FREE[0]))
        self.assertEqual(self.state()['excluded'][FREE[0]]['verdict'], 'not_tested')
        self.assertEqual(len([c for c in fake.calls if c[0] == FREE[1]]), 11)                 # the next model was not touched by it
        result = self.state()['result']
        self.assertEqual(result['not_tested'], [FREE[0]])

    def test_a_plain_failure_is_not_waited_for(self):
        waits = []
        fake = Fake(self.repo, patch=lambda s, tr, r: s['kind'] == 'probe' and s['model'] == SARVAM[0] and r.update(probe=dict(r['probe'], accepted_actions=1)))
        make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0]), sleep=waits.append).run()
        self.assertEqual(waits, [])
        self.assertEqual(self.state()['excluded'][SARVAM[0]]['verdict'], 'exclude')

    def test_episodes_lost_to_a_limit_set_the_model_aside_as_not_tested_but_other_provider_stops_stay_breaker(self):
        def patch(step, translation, result):
            if step['kind'] == 'episode' and step['model'] == FREE[0]:
                result['row'] = dict(result['row'], provider_loss=True, provider_limited=True, completed=False, scored=False, metrics=None)
        fake = Fake(self.repo, patch=patch)
        make_run(self.env, self.repo, fake, queue=queue_of(FREE[0]), **FAST).run()
        self.assertEqual(self.state()['excluded'][FREE[0]]['verdict'], 'not_tested')

        def other(step, translation, result):
            if step['kind'] == 'episode' and step['model'] == FREE[0]:
                result['row'] = dict(result['row'], provider_loss=True, completed=False, scored=False, metrics=None)
        self.tearDown(), self.setUp()
        make_run(self.env, self.repo, Fake(self.repo, patch=other), queue=queue_of(FREE[0]), **FAST).run()
        self.assertEqual(self.state()['excluded'][FREE[0]]['verdict'], 'provider_breaker')


class TheRealShimAndPi(Base):
    """Real Pi, the real shim and guard, a transport that answers 429 to everything: the episode is a rate limit, not a failed model."""

    def test_an_episode_answered_429_to_the_end_is_classed_provider_limited(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts'))
        import harness_bare_episode as ep
        import harness_bare_run as script
        limited = lambda request: (429, {}, b'{"error":{"message":"Provider returned error"}}')           # noqa: E731
        with tempfile.TemporaryDirectory() as scratch:
            fn = script.build_episode_fn({'openrouter': limited}, {'openrouter': 'standin'}, scratch)
            step = [s for s in queue_of(FREE[0]) if s['kind'] == 'probe'][0]
            result = fn(step, None, None)
        self.assertTrue(result['stop'].startswith('provider_limited'), result['stop'])
        facts = ep.probe_facts(result)
        self.assertTrue(facts['provider_limited'])
        self.assertFalse(facts['provider_stopped'])
        self.assertEqual(bc.probe_verdict(facts, 'openrouter')[0], 'not_tested')
        self.assertTrue(ep.row_for_decide(result, 0)['provider_limited'])


if __name__ == '__main__':
    unittest.main()
