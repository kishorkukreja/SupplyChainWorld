"""S01 v0.7 change 3: the first observation is full, every later one shows only what changed.

Property tests (Hypothesis), fuzz tests and checker mutation tests. What is proven:

* the full state is reconstructible from the first view plus the changes, for any generated action sequence (and the
  runner's rebuild and the checker's own rebuild agree with each other and with the runner's real view at every step);
* the changes are minimal (nothing unchanged is repeated) and much smaller than the full views they replace;
* the recorded transcript replays exactly;
* no observation or change carries hidden state: hidden-outcome twins are observation-identical before the firm notice;
* the independent checker accepts every valid recorded run and rejects tampered observations, steps and quantities.

Traceability: change 3 -> ChangesOnlyObservations, ObservationFuzz, CheckerMutation, DeltaFormat (see
docs/acceptance/s01-v07-traceability.md).
"""
import json
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import agent_runner_v7 as r7
from supplychainworld import dynamic_verifier_v7 as vf7
from supplychainworld.dynamic_verifier_v6 import OUTCOME_WORDS
from support.regression import load_regressions, record_on_failure
from support.s01_v7 import V7
from test_s01_v7_property import twin_of
from support.s01_versions import drive, fixture_or_generated, informed_call

scenarios = fixture_or_generated(V7)
JSON_LEAVES = st.one_of(st.none(), st.booleans(), st.integers(-10 ** 6, 10 ** 6), st.text(max_size=6))
JSON_DOCS = st.recursive(JSON_LEAVES, lambda inner: st.one_of(
    st.lists(inner, max_size=4), st.dictionaries(st.text(max_size=4), inner, max_size=4)), max_leaves=14)


def raw_run(scenario, horizon, data, steps=30):
    """A run through the REAL runner whose agent reads the observations itself (no help from the test adapter)."""
    runner = r7.ObservableRunnerV7(V7.world(scenario, horizon))
    tracker, n = r7.ViewTracker(), {'n': 0}

    def agent(observation):
        view = tracker.update(observation)
        n['n'] += 1
        if n['n'] > steps:
            return {'tool': 'advance_day', 'arguments': {}}
        return informed_call(V7, view, data)
    return runner.run(agent), runner


class DeltaFormat(unittest.TestCase):
    """The change format on its own: apply(old, diff(old, new)) == new, strictly, in both implementations."""

    @given(JSON_DOCS, JSON_DOCS)
    @settings(max_examples=300)
    def test_applying_the_change_gives_back_the_new_value_exactly(self, old, new):
        if r7._same(old, new):
            return
        node = r7.diff_node(old, new)
        got = r7.apply_node(old, node)
        self.assertTrue(r7._same(got, new), (old, new, node, got))
        # the checker's own implementation of the format gives the same result
        noops = []
        got2 = vf7._apply_node(old, json.loads(json.dumps(node)), noops, '$')
        self.assertTrue(vf7.same(got2, new))
        self.assertEqual(noops, [], 'a change from diff_node is never a no-op')

    @given(JSON_DOCS, JSON_DOCS)
    @settings(max_examples=100)
    def test_a_change_never_edits_its_input(self, old, new):
        if r7._same(old, new):
            return
        before, node = deepcopy(old), r7.diff_node(old, new)
        node_before = deepcopy(node)
        r7.apply_node(old, node)
        self.assertEqual(old, before)
        self.assertEqual(node, node_before)

    def test_true_is_not_one_and_a_retype_is_a_change(self):
        for old, new in ((1, True), (True, 1), (1.0, 1), (0, False), ([], {}), ({}, []), (None, 0)):
            self.assertFalse(r7._same(old, new))
            self.assertTrue(type(r7.apply_node(old, r7.diff_node(old, new))) is type(new))

    def test_a_pinned_change_is_small_and_readable(self):
        old = {'day': 1, 'orders': [{'delivered': 0, 'status': 'open'}, {'delivered': 0, 'status': 'open'}], 'signals': []}
        new = {'day': 2, 'orders': [{'delivered': 0, 'status': 'open'}, {'delivered': 8, 'status': 'complete'}],
               'signals': [{'day': 2, 'level': 'low'}], 'extra': 1}
        self.assertEqual(r7.diff_node(old, new), {
            'changed': {'day': 2, 'orders': {'items': {'1': {'changed': {'delivered': 8, 'status': 'complete'}}}},
                        'signals': {'append': [{'day': 2, 'level': 'low'}]}},
            'added': {'extra': 1}})

    def test_a_damaged_change_is_refused_not_guessed_at(self):
        old = {'a': [1, 2], 'b': 1}
        for bad in ({}, {'nope': 1}, {'replace': 1, 'changed': {}}, {'changed': {'zz': 1}}, {'added': {'a': 1}},
                    {'removed': ['zz']}, {'items': {'0': 1}}, {'changed': {'a': {'items': {'9': 1}}}},
                    {'changed': {'a': {'append': 5}}}, {'changed': {'a': {'changed': {'x': 1}}}}):
            with self.assertRaises(ValueError, msg=bad):
                r7.apply_node(old, bad)
            noops = []
            with self.assertRaises(vf7._Bad, msg=bad):
                vf7._apply_node(old, bad, noops, '$')


class ChangesOnlyObservations(unittest.TestCase):
    @given(scenarios, st.data())
    @settings(max_examples=60)
    def test_the_full_state_is_rebuilt_from_the_first_view_plus_the_changes_for_any_action_sequence(self, sc, data):
        scenario, horizon = sc
        transcript, runner = raw_run(scenario, horizon, data)
        attempts = transcript['attempts']
        self.assertTrue(attempts)
        rebuilt = r7.reconstruct_views(transcript)                       # the runner side
        theirs, problems = vf7.reconstruct_observations(transcript)       # the checker's own implementation
        self.assertEqual(problems, [])
        self.assertEqual(len(rebuilt), len(attempts))
        for a, mine, other in zip(attempts, rebuilt, theirs):
            self.assertEqual(mine, a['view_before'])                      # equals the full view the world really had
            self.assertEqual(other, a['view_before'])
        self.assertEqual(rebuilt[0], transcript['initial']['view'])
        # the last view plus the last attempt's effect is the final state
        self.assertEqual(vf7.verify_observations(V7.scenario_dict(runner._world), transcript, horizon_days=horizon), [])

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_first_observation_full_then_only_deltas_with_consecutive_steps_and_no_unchanged_section(self, sc, data):
        scenario, horizon = sc
        transcript, _ = raw_run(scenario, horizon, data)
        obs = [a['observation'] for a in transcript['attempts']]
        self.assertEqual(obs[0]['mode'], 'full')
        self.assertEqual({'mode', 'step', *r7.VIEW_KEYS}, set(obs[0]))
        self.assertEqual([o['step'] for o in obs], list(range(len(obs))))
        views = [a['view_before'] for a in transcript['attempts']]
        for n in range(1, len(obs)):
            o, prev, cur = obs[n], views[n - 1], views[n]
            self.assertEqual(o['mode'], 'delta')
            self.assertEqual(set(o) - {'lateness_cost'}, {'mode', 'step', 'clock', 'last_outcome', 'changes'})
            self.assertEqual(o['clock'], cur['clock'])
            self.assertEqual(o['last_outcome'], cur['last_outcome'])
            for section in r7.CHANGING_SECTIONS:
                self.assertEqual(section in o['changes'], prev[section] != cur[section], f'{section} at step {n}')
            self.assertEqual('lateness_cost' in o, prev['lateness_cost'] != cur['lateness_cost'])
            if 'lateness_cost' in o:
                self.assertEqual(o['lateness_cost'], cur['lateness_cost'])     # the new line, whole

    @given(scenarios, st.data())
    @settings(max_examples=30)
    def test_the_changes_are_much_smaller_than_the_repeated_full_views(self, sc, data):
        scenario, horizon = sc
        transcript, _ = raw_run(scenario, horizon, data, steps=12)
        attempts = transcript['attempts']
        if len(attempts) < 3:
            return
        later = attempts[1:]
        self.assertLess(sum(len(json.dumps(a['observation'])) for a in later),
                        sum(len(json.dumps(a['view_before'])) for a in later) // 3)

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_the_recorded_transcript_replays_exactly_and_the_whole_run_passes_the_checker(self, sc, data):
        scenario, horizon = sc
        transcript, runner = raw_run(scenario, horizon, data)
        ok, diffs = V7.replay(transcript, V7.factory(scenario, horizon))
        self.assertTrue(ok, diffs)
        world = runner._world
        report = vf7.verify_run(V7.scenario_dict(world), world.history(), transcript, horizon_days=horizon,
                                scorecard=world.scorecard() if world.snapshot()['phase'] == 'complete' else None)
        self.assertEqual(report.violations, [])
        self.assertEqual(json.loads(json.dumps(transcript)), transcript)    # JSON-safe, so a stored copy replays too

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_read_state_returns_the_complete_current_view_and_does_not_disturb_the_chain(self, sc, data):
        scenario, horizon = sc
        runner = r7.ObservableRunnerV7(V7.world(scenario, horizon))
        tracker = r7.ViewTracker()
        n = {'n': 0}

        def agent(observation):
            view = tracker.update(observation)
            n['n'] += 1
            if n['n'] > 20:
                return {'tool': 'advance_day', 'arguments': {}}
            if data.draw(st.booleans()):
                return {'tool': 'read_state', 'arguments': {}}
            return informed_call(V7, view, data)
        transcript = runner.run(agent)
        for a in transcript['attempts']:
            if a['tool'] == 'read_state' and a['accepted'] and not a['arguments'].get('section'):
                self.assertEqual(a['result']['data'], a['view_before'])     # the whole current view, not a change
        self.assertEqual(vf7.verify_observations(V7.scenario_dict(runner._world), transcript, horizon_days=horizon), [])

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_no_observation_or_change_carries_hidden_state_and_outcome_twins_look_identical_before_the_notice(self, sc, data):
        scenario, horizon = sc
        try:
            twin_world = V7.world(twin_of(scenario), horizon)
        except ValueError:
            return
        transcript, _ = raw_run(scenario, horizon, data, steps=14)
        calls = [{'tool': a['tool'], 'arguments': a['arguments']} for a in transcript['attempts']]
        cursor = iter(calls)
        tw_runner = r7.ObservableRunnerV7(twin_world)
        twin = tw_runner.run(lambda obs: next(cursor, None))
        for a, b in zip(transcript['attempts'], twin['attempts']):
            if a['view_before']['state']['notices'] or b['view_before']['state']['notices']:
                break
            self.assertEqual(a['observation'], b['observation'], 'the changes differed between hidden-outcome twins')
        keys, text = [], []
        for a in transcript['attempts']:
            vf7._keys(a['observation'], keys)
            if not a['view_before']['state']['notices']:
                text.append(json.dumps(a['observation']).lower())
        self.assertEqual(keys, [])
        for t in text:
            for word in OUTCOME_WORDS + ('delay_outcome', 'delayed_arrival_day'):
                self.assertNotIn(word, t)

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_scripted_baselines_read_changes_only_observations_and_give_the_same_outcome_as_with_full_views(self, sc, data):
        scenario, horizon = sc
        policy = data.draw(st.sampled_from(V7.policies))
        transcript = r7.ObservableRunnerV7(V7.world(scenario, horizon)).run(r7.scripted_policy_v7(policy))
        # the same policy fed full views by an adapter gives the same calls
        runner = r7.ObservableRunnerV7(V7.world(scenario, horizon))
        inner = r7.scripted_policy_v6(policy)

        def full_view_agent(observation, _t=r7.ViewTracker()):
            call = inner(_t.update(observation))
            if call and call['tool'] == 'release_production' and call['arguments']['quantity'] < 1:
                return {'tool': 'advance_day', 'arguments': {}}
            return call
        again = runner.run(full_view_agent)
        self.assertEqual([(a['tool'], a['arguments']) for a in transcript['attempts']],
                         [(a['tool'], a['arguments']) for a in again['attempts']])
        self.assertEqual(transcript['scorecard'], again['scorecard'])

    def test_saved_regressions_still_pass(self):
        for example in load_regressions('v07_observations'):
            with record_on_failure('v07_observations', example):
                self.assertTrue(r7._same(r7.apply_node(example['old'], r7.diff_node(example['old'], example['new'])), example['new']))


class CheckerMutation(unittest.TestCase):
    """The independent checker accepts every valid run (above) and rejects every tampered one."""

    @staticmethod
    def _leaf_paths(node, path=()):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from CheckerMutation._leaf_paths(v, path + (k,))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from CheckerMutation._leaf_paths(v, path + (i,))
        else:
            yield path, node

    @given(scenarios, st.data(), st.randoms(use_true_random=False))
    @settings(max_examples=60)
    def test_any_changed_number_or_flag_in_a_later_observation_is_rejected(self, sc, data, rnd):
        scenario, horizon = sc
        transcript, runner = raw_run(scenario, horizon, data, steps=16)
        sd = V7.scenario_dict(runner._world)
        spots = [(i, p, v) for i, a in enumerate(transcript['attempts'][1:], 1)
                 for p, v in self._leaf_paths({k: x for k, x in a['observation'].items() if k not in ('mode', 'step')})
                 if type(v) in (int, bool)]
        if not spots:
            return
        i, path, value = rnd.choice(spots)
        new = (not value) if type(value) is bool else rnd.choice([value + 1, value - 1, value + 7, 0, -1])
        if new == value and type(new) is type(value):
            return
        bad = deepcopy(transcript)
        node = bad['attempts'][i]['observation']
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = new
        problems = vf7.verify_observations(sd, bad, horizon_days=horizon)
        self.assertTrue(problems, f'a tampered observation passed: step {i} {path} {value!r} -> {new!r}')

    @given(scenarios, st.data(), st.sampled_from(['drop', 'duplicate', 'swap', 'first_delta', 'second_full', 'step_shift',
                                                  'repeat_section', 'drop_clock', 'extra_key', 'private_key']))
    @settings(max_examples=80)
    def test_structural_tampering_with_the_observations_is_rejected(self, sc, data, how):
        scenario, horizon = sc
        transcript, runner = raw_run(scenario, horizon, data, steps=16)
        sd = V7.scenario_dict(runner._world)
        attempts = transcript['attempts']
        if len(attempts) < 3:
            return
        bad = deepcopy(transcript)
        a = bad['attempts']
        if how == 'drop':
            del a[1]
        elif how == 'duplicate':
            a.insert(2, deepcopy(a[1]))
        elif how == 'swap':
            a[1]['observation'], a[2]['observation'] = a[2]['observation'], a[1]['observation']
        elif how == 'first_delta':
            a[0]['observation'] = deepcopy(a[1]['observation'])
        elif how == 'second_full':
            a[1]['observation'] = dict(deepcopy(a[0]['observation']), step=1)
        elif how == 'step_shift':
            a[2]['observation']['step'] += 1
        elif how == 'repeat_section':
            a[1]['observation']['changes']['tools'] = {'replace': deepcopy(attempts[0]['view_before']['tools'])}
        elif how == 'drop_clock':
            del a[1]['observation']['clock']
        elif how == 'extra_key':
            a[1]['observation']['verdict'] = 'fine'
        else:
            a[1]['observation']['changes'].setdefault('state', {}).setdefault('added', {})['delay_outcome'] = 'none'
        problems = vf7.verify_observations(sd, bad, horizon_days=horizon)
        self.assertTrue(problems, how)

    @given(scenarios, st.data(), st.integers(-3, 20))
    @settings(max_examples=60)
    def test_a_changed_recorded_quantity_or_flag_is_rejected(self, sc, data, new_quantity):
        scenario, horizon = sc
        transcript, runner = raw_run(scenario, horizon, data, steps=24)
        sd = V7.scenario_dict(runner._world)
        spots = [i for i, a in enumerate(transcript['attempts'])
                 if a['accepted'] and a['tool'] in ('release_production', 'commit_recovery')]
        if not spots:
            return
        i = data.draw(st.sampled_from(spots))
        a = transcript['attempts'][i]
        if a['arguments'].get('quantity') == new_quantity:
            return
        bad = deepcopy(transcript)
        bad['attempts'][i]['arguments']['quantity'] = new_quantity
        self.assertTrue(vf7.verify_observations(sd, bad, horizon_days=horizon), 'a changed recorded quantity passed')
        flipped = deepcopy(transcript)
        flipped['attempts'][i]['accepted'] = False
        self.assertTrue(vf7.verify_observations(sd, flipped, horizon_days=horizon), 'a flipped accepted flag passed')

    @given(scenarios, st.data())
    @settings(max_examples=40)
    def test_a_zero_quantity_recorded_as_accepted_is_rejected_by_the_checker(self, sc, data):
        scenario, horizon = sc
        transcript, runner = raw_run(scenario, horizon, data, steps=24)
        sd = V7.scenario_dict(runner._world)
        spots = [i for i, a in enumerate(transcript['attempts']) if a['accepted'] and a['tool'] == 'release_production']
        if not spots:
            return
        bad = deepcopy(transcript)
        bad['attempts'][data.draw(st.sampled_from(spots))]['arguments']['quantity'] = 0
        codes = {v['code'] for v in vf7.verify_observations(sd, bad, horizon_days=horizon)}
        self.assertTrue(codes & {'invalid_quantity', 'observation_state_mismatch'}, codes)


class ObservationFuzz(unittest.TestCase):
    JUNK = st.one_of(JSON_DOCS, st.floats(allow_nan=True, allow_infinity=True))

    @given(JUNK)
    @settings(max_examples=200)
    def test_junk_as_an_observation_is_refused_by_the_tracker_and_never_crashes_the_checker(self, junk):
        with self.assertRaises(ValueError):
            r7.ViewTracker().update(junk)
        fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-sudden-5d')
        runner = V7.runner(fixture['scenario'], fixture['horizon_days'])
        transcript = runner.run(lambda view: {'tool': 'advance_day', 'arguments': {}})
        bad = deepcopy(transcript)
        bad['attempts'][1]['observation'] = junk
        self.assertTrue(vf7.verify_observations(fixture['scenario'], bad, horizon_days=fixture['horizon_days']))

    @given(JUNK)
    @settings(max_examples=150)
    def test_junk_as_a_whole_transcript_or_attempt_list_never_crashes_the_checker_and_is_never_clean(self, junk):
        fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-sudden-5d')
        for transcript in (junk, {'attempts': junk}, {'attempts': [junk]}, {'attempts': [{'observation': junk}]}):
            problems = vf7.verify_observations(fixture['scenario'], transcript, horizon_days=fixture['horizon_days'])
            self.assertTrue(problems)

    def test_the_tracker_refuses_a_missing_repeated_or_reordered_observation(self):
        fixture = next(f for f in V7.fixtures() if f['fixture_id'] == 's07-sudden-5d')
        runner = V7.runner(fixture['scenario'], fixture['horizon_days'])
        t = runner.run(lambda view: {'tool': 'advance_day', 'arguments': {}})
        obs = [a['observation'] for a in t['attempts']]
        for order in ([1, 0, 2], [0, 2], [0, 0], [1]):
            tracker = r7.ViewTracker()
            with self.assertRaises(ValueError):
                for k in order:
                    tracker.update(obs[k])
        tracker = r7.ViewTracker()
        for o in obs:
            tracker.update(o)

    @given(scenarios, st.data())
    @settings(max_examples=30)
    def test_a_tool_only_agent_that_sees_text_only_still_reconstructs_the_state(self, sc, data):
        scenario, horizon = sc
        runner = r7.ObservableRunnerV7(V7.world(scenario, horizon))
        tracker, mine = r7.ViewTracker(), []

        def agent(observation):
            text = json.dumps(observation)                                       # everything the agent sees is text
            view = tracker.update(json.loads(text))
            mine.append(view)
            return informed_call(V7, view, data) if len(mine) < 25 else {'tool': 'advance_day', 'arguments': {}}
        t = runner.run(agent)
        self.assertEqual(mine, [a['view_before'] for a in t['attempts']])


if __name__ == '__main__':
    unittest.main()
