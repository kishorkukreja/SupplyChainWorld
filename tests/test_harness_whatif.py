"""The what-if projection `calc_whatif` (issue #60). No model call: the real S01 v0.9 world is the oracle.

Traceability:
  the projection equals the real world for any buys and production, from any day after the notice ............ Twin (property)
  the answer is built from the visible state only: an unannounced delay is not in it, no hidden key appears .. NoLeak
  malformed, extreme or adversarial arguments are refused cleanly, nothing changes, nothing crashes ........... Fuzz (property)
  it proposes nothing: the same arguments give the same answer, and it never calls the world ................. Pure
  over the server session and the JSON-RPC loop: listed only when the switch is on, answered, world untouched .. EndToEnd
  the switch value and the final profile are pinned in the config hash, the older hashes stay ................. Config
"""
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import episode_grade as eg
from supplychainworld import harness_config as hc
from supplychainworld import harness_domain as hd
from supplychainworld import harness_profiles as hprof
from supplychainworld import harness_whatif as hw
from supplychainworld import world_mcp_checked as wc
from supplychainworld import world_mcp_hooked_v9 as hv9
from supplychainworld import world_mcp_v8 as v8
from supplychainworld import world_mcp_v9 as w9
from supplychainworld.eval19_v5 import HIDDEN_KEYS

FIXTURES = ('s09-sudden-5d', 's09-warned-delayed-10d', 's09-warned-no-delay-10d', 's09-multitier-cancel-10d', 's09-alt-cheaper-10d')
PROP = settings(max_examples=60, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))


class Real:
    """The real world through its own tool interface, one action id per call."""

    def __init__(self, fixture_id):
        self.fixture = w9.fixture_by_id(fixture_id)
        self.dir = tempfile.TemporaryDirectory()
        self.s = w9.WorldSessionV9(self.fixture, self.dir.name)
        self.n = 0

    def call(self, tool, **args):
        self.n += 1
        return json.loads(self.s.call(tool, {'action_id': 'a%d' % self.n, **args}))

    def view(self):
        return self.s._runner.view()

    def close(self):
        self.dir.cleanup()


def open_demand(view):
    return sum(o['quantity'] - o['delivered'] - o['cancelled'] for o in view['state']['orders'] if o['status'] == 'open')


def max_release(view):
    st_, cap = view['state'], view['rules']['capacity']
    return max(0, min(cap, st_['component_on_hand'], open_demand(view) - st_['finished_on_hand']))


@st.composite
def scenario(draw):
    fid = draw(st.sampled_from(FIXTURES))
    fixture = w9.fixture_by_id(fid)
    notice = fixture['scenario']['notice_day'] or 1
    horizon = fixture['horizon_days']
    start = draw(st.integers(min_value=min(notice, horizon), max_value=horizon))
    prefix = [draw(st.integers(0, 100)) for _ in range(start - 1)]       # percent of the most that can be released each day
    plan = draw(st.lists(st.integers(0, 6), max_size=horizon))
    rule = draw(st.sampled_from(hw.RULES))
    through = draw(st.integers(start, horizon))
    picks = draw(st.lists(st.sampled_from(('expedite', 'alternate')), unique=True, max_size=2))
    fractions = {c: draw(st.integers(1, 100)) for c in picks}
    return fid, start, prefix, plan, rule, through, picks, fractions


def play_to(real, start, prefix):
    for pct in prefix:
        real.call('release_production', quantity=max_release(real.view()) * pct // 100)
        real.call('advance_day', days=1)
    assert real.view()['state']['day'] == start


def valid_buys(view, picks, fractions):
    offers = (view['rules'].get('recovery_offers') or {})
    remaining = offers.get('budget_remaining', 0)
    buys = []
    for choice in picks:
        today = (offers.get(choice) or {}).get('today')
        if not today or today['unit_cost'] <= 0:
            continue
        top = min(today['max_units'], remaining // today['unit_cost'])
        if top < 1:
            continue
        quantity = max(1, top * fractions[choice] // 100)
        buys.append({'choice': choice, 'quantity': quantity})
        remaining -= quantity * today['unit_cost']
    return buys


class Twin(unittest.TestCase):
    @PROP
    @given(scenario())
    def test_the_projection_equals_the_real_world(self, case):
        fid, start, prefix, plan, rule, through, picks, fractions = case
        real = Real(fid)
        try:
            play_to(real, start, prefix)
            view = real.view()
            buys = valid_buys(view, picks, fractions)
            args = {'buys': buys, 'production': plan, 'production_rule': rule, 'through_day': through}
            before = copy.deepcopy(view)
            out = hw.run(args, view)
            self.assertEqual(view, before)                                         # the view the tool read is untouched
            for b in buys:
                self.assertTrue(real.call('commit_recovery', choice=b['choice'], quantity=b['quantity'])['accepted'])
            for day in range(start, through + 1):
                i = day - start
                q = plan[i] if i < len(plan) else (max_release(real.view()) if rule == 'max' else 0)
                real.call('release_production', quantity=q)                       # a refused release leaves nothing released, as projected
                real.call('advance_day', days=1)
            closes = {h['day']: h['details'] for h in real.s.world.history() if h['kind'] == 'day_close' and start <= h['day'] <= through}
            self.assertEqual(sorted(closes), list(range(start, through + 1)))
            for row in out['days']:
                got = closes[row['day']]
                self.assertEqual((row['produced'], row['shipped'], row['penalties'], row['cancelled']),
                                 (got['produced'], got['shipments'], got['penalties'], got['cancelled']), row['day'])
            snap = real.s.world.snapshot()
            t = out['totals']
            self.assertEqual((t['recovery_spend_total_usd'], t['penalties_total_usd']), (snap['incremental_spend'], snap['penalties']))
            for row, o in zip(out['orders'], snap['orders']):
                self.assertEqual((row['order_id'], row['delivered'], row['cancelled'], row['status'], row['penalty_total_usd']),
                                 (o['order_id'], o['delivered'], o['cancelled'], o['status'], o['penalty_total']))
            self.assertEqual(out['reaches_end_of_run'], through == real.fixture['horizon_days'])
            if out['reaches_end_of_run']:
                done = next(h for h in real.s.world.history() if h['kind'] == 'episode_complete')['details']
                self.assertEqual((t['components_end'], t['finished_end']), (snap['component_on_hand'], snap['finished_on_hand']))
                self.assertEqual((t['salvage_credit_usd'], t['net_cost_usd']), (done['salvage_credit'], done['net_cost']))
                card = eg.grade_episode(fid, Path(real.dir.name) / w9.EPISODE)['scorecard']
                self.assertEqual([r['otif'] for r in out['orders']], [r['otif'] for r in card['service']['orders']])
        finally:
            real.close()


class NoLeak(unittest.TestCase):
    def test_an_unannounced_delay_is_not_in_the_projection(self):
        real = Real('s09-warned-delayed-10d')
        try:
            view = real.view()                          # day 1: the warning is visible, the delay is not
            out = hw.run({'production': [0, 0, 0]}, view)
            day3 = next(r for r in out['days'] if r['day'] == 3)
            self.assertEqual(day3['received'], view['state']['lots'][0]['quantity'])      # it assumes the promised day holds
            self.assertIn('arrival day shown in the visible state holds', out['assumes'][0])
            text = json.dumps(out)
            for key in HIDDEN_KEYS:
                self.assertNotIn(key, text)
            hidden = real.fixture['scenario']
            for key in ('delayed_arrival_day', 'delay_outcome'):
                self.assertNotIn(json.dumps(key), text)
            self.assertNotIn(str(hidden['delay_outcome']) + '"', text.replace('"none"', ''))
        finally:
            real.close()

    @PROP
    @given(st.sampled_from(FIXTURES))
    def test_the_answer_depends_only_on_the_visible_view(self, fid):
        real = Real(fid)
        try:
            view = real.view()
            slim = {k: view[k] for k in ('clock', 'state', 'rules')}                 # what the tool reads, and no more
            self.assertEqual(hw.run({}, view), hw.run({}, slim))
        finally:
            real.close()


def json_values():
    leaf = st.none() | st.booleans() | st.integers(-10 ** 12, 10 ** 12) | st.floats(allow_nan=True, allow_infinity=True) | st.text(max_size=30)
    return st.recursive(leaf, lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=12), c, max_size=4), max_leaves=12)


class Fuzz(unittest.TestCase):
    VIEWS = {}

    @classmethod
    def setUpClass(cls):
        for fid in FIXTURES:
            real = Real(fid)
            cls.VIEWS[fid] = copy.deepcopy(real.view())
            real.close()

    @PROP
    @given(st.sampled_from(FIXTURES), json_values())
    def test_any_arguments_are_refused_cleanly_or_answered(self, fid, arguments):
        view = copy.deepcopy(self.VIEWS[fid])
        before = copy.deepcopy(view)
        try:
            out = hw.run(arguments, view)
        except hd.DomainError:
            out = None
        self.assertEqual(view, before)
        if out is not None:
            json.dumps(out, allow_nan=False)

    @PROP
    @given(st.sampled_from(FIXTURES), st.dictionaries(st.sampled_from(('buys', 'production', 'production_rule', 'through_day', 'extra')), json_values(), max_size=5))
    def test_the_declared_fields_with_any_values(self, fid, arguments):
        try:
            out = hw.run(arguments, copy.deepcopy(self.VIEWS[fid]))
        except hd.DomainError:
            return
        json.dumps(out, allow_nan=False)

    @PROP
    @given(st.sampled_from(FIXTURES), json_values())
    def test_a_malformed_view_is_refused_cleanly(self, fid, junk):
        for broken in (junk, {'state': junk, 'rules': junk}, {**self.VIEWS[fid], 'state': junk}, {**self.VIEWS[fid], 'rules': junk}):
            try:
                hw.run({}, broken)
            except hd.DomainError:
                pass

    def test_the_named_bad_cases(self):
        view = self.VIEWS['s09-sudden-5d']
        for args in ({'buys': [{'choice': 'expedite', 'quantity': 10 ** 9}]}, {'buys': [{'choice': 'expedite', 'quantity': 1}] * 2},
                     {'buys': [{'choice': 'sell', 'quantity': 1}]}, {'production': [-1]}, {'production': [True]}, {'production': 'max'},
                     {'through_day': 0}, {'through_day': 10 ** 9}, {'production_rule': 'all'}, {'nope': 1}, [], None, 'x'):
            with self.assertRaises(hd.DomainError, msg=args):
                hw.run(args, view)

    def test_a_closed_episode_is_refused(self):
        view = copy.deepcopy(self.VIEWS['s09-sudden-5d'])
        view['state']['phase'] = 'complete'
        with self.assertRaises(hd.DomainError):
            hw.run({}, view)


class Pure(unittest.TestCase):
    @PROP
    @given(scenario())
    def test_same_arguments_same_answer_and_the_view_is_unchanged(self, case):
        fid, start, prefix, plan, rule, through, picks, fractions = case
        real = Real(fid)
        try:
            play_to(real, start, prefix)
            view = real.view()
            args = {'buys': valid_buys(view, picks, fractions), 'production': plan, 'production_rule': rule}
            before = copy.deepcopy(view)
            self.assertEqual(hw.run(args, view), hw.run(args, view))
            self.assertEqual(view, before)
        finally:
            real.close()

    def test_it_proposes_nothing(self):
        out = hw.run({}, Real('s09-sudden-5d').view())
        self.assertEqual(set(out), {'through_day', 'reaches_end_of_run', 'assumes', 'issues', 'days', 'orders', 'totals'})
        self.assertNotIn('recommend', json.dumps(out).lower())

    def test_an_infeasible_release_is_listed_and_treated_as_nothing(self):
        view = Real('s09-sudden-5d').view()
        out = hw.run({'production': [10 ** 6]}, view)
        self.assertEqual(out['days'][0]['produced'], 0)
        self.assertTrue(out['issues'] and 'cannot be released' in out['issues'][0])


class EndToEnd(unittest.TestCase):
    def setUp(self):         # the real server process swaps the tool loader for its own lifetime; this does the same, then puts it back
        patcher = mock.patch.object(v8, 'load_tools', lambda _tool_set: w9.load_tools())
        patcher.start()
        self.addCleanup(patcher.stop)

    def session(self, d, mode):
        return hv9.HookedWorldSessionV9(w9.fixture_by_id('s09-sudden-5d'), d, hooks_before=True, domain_tools=mode)

    def test_listed_only_when_the_switch_is_on(self):
        for mode, listed in (('calculators', False), ('calculators_whatif', True)):
            with tempfile.TemporaryDirectory() as d:
                names = {t['name'] for t in hv9.hooked.listed_tools(self.session(d, mode), 'v0.9')}
                self.assertEqual('calc_whatif' in names, listed)
                self.assertTrue(names >= set(hd.DOMAIN_TOOL_NAMES))
        with tempfile.TemporaryDirectory() as d:                    # on the level 0 setting a call to it is an unknown tool, not an answer
            out = json.loads(self.session(d, 'calculators').call('calc_whatif', {}))
            self.assertFalse(out['accepted'])

    def test_it_answers_through_the_json_rpc_loop_and_the_world_is_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            s = self.session(d, 'calculators_whatif')
            s.call('read_state', {})
            before = json.dumps(s.episode(), sort_keys=True)
            msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                     'params': {'name': 'calc_whatif', 'arguments': {'buys': [{'choice': 'expedite', 'quantity': 4}], 'production': [2, 4]}}},
                    {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'calc_whatif', 'arguments': {'buys': 'x'}}}]
            out = io.StringIO()
            hv9.hooked.serve(s, 'v0.9', io.StringIO('\n'.join(json.dumps(m) for m in msgs) + '\n'), out)
            replies = [json.loads(line) for line in out.getvalue().splitlines()]
            self.assertIn('calc_whatif', json.dumps(replies[0]))
            good = json.loads(replies[1]['result']['content'][0]['text'])
            self.assertTrue(good['accepted'])
            self.assertEqual(good['data']['days'][0]['day'], 1)
            bad = json.loads(replies[2]['result']['content'][0]['text'])
            self.assertFalse(bad['accepted'])
            self.assertEqual(json.dumps(s.episode(), sort_keys=True), before)            # no state, journal or transcript change
            self.assertTrue(eg.grade_episode('s09-sudden-5d', Path(d) / w9.EPISODE)['verifier_feasible'])


class Config(unittest.TestCase):
    def test_the_tool_is_pinned_and_the_older_hashes_stay(self):
        base = {'tool_set': 'v0.9', 'domain_tools': 'calculators'}
        plus = dict(base, domain_tools='calculators_whatif')
        a, b = hc.build_config(base), hc.build_config(plus)
        self.assertNotEqual(hc.config_hash(a), hc.config_hash(b))
        self.assertIn('calc_whatif', json.dumps(b))
        self.assertNotIn('calc_whatif', json.dumps(a))
        for name, old in (('pi_bare', '21c04af709'), ('full_v1', 'b70233a0ff'), ('pi_bare_v9', '0e2f07b000'), ('full_v1_v9', '8a14159991')):
            self.assertTrue(hprof.config_hash_for(name).startswith(old), name)

    def test_the_final_profile_has_everything_on(self):
        _, sw = hprof.stage4_for('full_v3_v9')
        _, v2 = hprof.stage4_for('full_v2_v9')
        self.assertEqual(sw['domain_tools'], 'calculators_whatif')
        self.assertEqual({k: v for k, v in sw.items() if k != 'domain_tools'}, {k: v for k, v in v2.items() if k != 'domain_tools'})
        self.assertEqual(hprof.advisor_config('full_v3_v9')['mode'], 'on_request')
        args = hprof.world_server_args('full_v3_v9', 's09-sudden-5d', '/x')
        self.assertEqual(args[args.index('--domain-tools') + 1], 'calculators_whatif')
        hc.check_checked_server_args(sw, args)           # the server arguments are the ones the switches describe

    def test_the_server_refuses_a_mode_that_differs_from_the_switches(self):
        _, sw = hprof.stage4_for('full_v3_v9')
        args = hprof.world_server_args('full_v3_v9', 's09-sudden-5d', '/x')
        bad = list(args)
        bad[bad.index('--domain-tools') + 1] = 'calculators'
        with self.assertRaises(ValueError):
            hc.check_checked_server_args(sw, bad)


if __name__ == '__main__':
    unittest.main()
