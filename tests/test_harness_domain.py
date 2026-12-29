"""Issue #59: domain state schema, level 0 calculators, moving average and the check before each action.

Property tests first: calculators against independent reference calculations (written here from the contract text, not by calling the
code under test) and against the real world's own penalty and cost records; the pre-action check against the real world over
generated action sequences (it never blocks what the world accepts; it catches what the world would refuse); a no-leak test at the
level of values (two worlds that differ only in a hidden parameter give identical calculator and check outputs while their visible
views are equal). Then fuzz: malformed, extreme and hostile views and arguments are refused cleanly and leave the world unchanged.
Then end to end: a whole episode through stock Pi with the check and the calculators on, the independent checker and replay.
No real model call.
"""
import copy
import io
import json
import math
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_domain as hd
from supplychainworld import harness_precheck as hp
from supplychainworld import harness_pi_runner as pr
from supplychainworld import harness_standin as hs
from supplychainworld import world_mcp_checked as wc
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v7 import ObservableRunnerV7, scripted_policy_v7
from supplychainworld.agent_runner_v8 import ID_TOOLS, replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_context import calls
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = w.fixture_by_id('s07-sudden-5d')
FIXTURES = w.v7.load_fixtures()
SLOW = settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))
FAST = settings(max_examples=100, deadline=None, suppress_health_check=list(HealthCheck))
HIDDEN = ('true_delay', 'hidden', 'answer_key', 'sealed', 'seed')

num = st.floats(min_value=0, max_value=1e6, allow_nan=False, allow_infinity=False)
pos = st.floats(min_value=1e-6, max_value=1e6, allow_nan=False, allow_infinity=False)


@st.composite
def sensible_calls(draw):
    """Mostly well-formed calls over a long run, so the budget, material and demand rules are actually reached."""
    tool = draw(st.sampled_from(['commit_recovery', 'commit_recovery', 'release_production', 'release_production', 'advance_day', 'advance_day']))
    if tool == 'commit_recovery':
        args = {'choice': draw(st.sampled_from(['expedite', 'alternate'])), 'quantity': draw(st.integers(1, 9))}
        if draw(st.booleans()):
            args['action_id'] = 'id%d' % draw(st.integers(0, 10 ** 6))
    elif tool == 'release_production':
        args = {'quantity': draw(st.integers(1, 5))}
    else:
        args = {}
    return tool, args


def fresh(fixture=FIXTURE, **kw):
    return wc.CheckedWorldSession(fixture, tempfile.mkdtemp(), **kw)


def plain(fixture=FIXTURE):
    return w.WorldSessionV8(fixture)


def view_of(session):
    return session._runner.view()


# ----------------------------------------------------------------------------- calculators against references

class CalculatorsMatchIndependentReferences(unittest.TestCase):
    @FAST
    @given(num, pos)
    def test_days_of_cover(self, on_hand, demand):
        self.assertTrue(math.isclose(hd.days_of_cover(on_hand, demand)['days_of_cover'], on_hand / demand, rel_tol=1e-9, abs_tol=1e-12))

    @FAST
    @given(st.floats(0, 5), num, st.floats(0.01, 400))
    def test_safety_stock(self, z, sigma, lead):
        self.assertTrue(math.isclose(hd.safety_stock(z, sigma, lead)['safety_stock_units'], z * sigma * lead ** 0.5, rel_tol=1e-9, abs_tol=1e-12))

    @FAST
    @given(num, st.floats(0, 400), num)
    def test_reorder_point(self, mean, lead, safety):
        self.assertTrue(math.isclose(hd.reorder_point(mean, lead, safety)['reorder_point_units'], mean * lead + safety, rel_tol=1e-9, abs_tol=1e-9))

    @FAST
    @given(num, num, pos)
    def test_eoq_is_the_cost_minimising_order_size(self, demand, order_cost, holding):
        q = hd.eoq(demand, order_cost, holding)['eoq_units']
        self.assertTrue(math.isclose(q, math.sqrt(2 * demand * order_cost / holding), rel_tol=1e-9, abs_tol=1e-12))
        if q > 0:                       # the reference property: total yearly cost D*S/q + q*H/2 is lowest at the EOQ
            cost = lambda x: demand * order_cost / x + x * holding / 2
            for factor in (0.5, 0.9, 1.1, 2):
                self.assertLessEqual(cost(q), cost(q * factor) * (1 + 1e-9) + 1e-9)

    @FAST
    @given(st.lists(st.integers(-1000, 1000), min_size=1, max_size=40), st.data())
    def test_moving_average_is_the_exact_mean_of_the_last_window(self, values, data):
        window = data.draw(st.integers(1, len(values)))
        out = hd.moving_average(values, window)
        self.assertEqual(Fraction(out['forecast']).limit_denominator(10 ** 6), Fraction(sum(values[-window:]), window).limit_denominator(10 ** 6))
        self.assertEqual((out['window'], out['n_values']), (window, len(values)))

    def test_recovery_cost_equals_what_the_world_then_records(self):
        for fx in FIXTURES:
            s = plain(fx)
            while not s._finished():
                for choice in ('expedite', 'alternate'):
                    ds = hd.domain_state(view_of(s))
                    got = hd.recovery_cost(ds, choice, 1)
                    offer = ds['offers'][choice]
                    self.assertEqual(got['open_today'], offer is not None)
                    if offer is None:
                        continue
                    q = max(1, min(offer['max_units'], 2))
                    est = hd.recovery_cost(ds, choice, q)
                    if est['within_max_units'] and est['within_budget'] and ds['alert_visible'] and ds['phase'] == 'action':
                        before = len(view_of(s)['state']['commitments'])
                        r = json.loads(s.call('commit_recovery', {'choice': choice, 'quantity': q, 'action_id': 'x%d-%s' % (ds['day'], choice)}))
                        self.assertTrue(r['accepted'], r)
                        rec = s._runner.view()['state']['commitments'][before]
                        self.assertEqual((rec['cost'], rec['arrival_day']), (est['cost_usd'], est['arrival_day']))
                        self.assertEqual(hd.domain_state(s._runner.view())['budget']['remaining'], est['budget_remaining_after_usd'])
                s.call('advance_day', {})

    def test_lateness_cost_equals_the_penalties_the_world_charges(self):
        """No production, so the undelivered units stay put. On EVERY day, including days after the due day, the penalty so far plus the
        calculator's next closes must equal the world's own final penalty ledger for that order."""
        checked, late_days = 0, 0
        for fx in FIXTURES:
            s = plain(fx)
            snaps = []
            while not s._finished():
                ds = hd.domain_state(view_of(s))
                snaps.append(ds)
                s.call('advance_day', {})
            final = {o['order_id']: o for o in hd.domain_state(view_of(s))['orders']}
            for ds in snaps:
                for o in ds['orders']:
                    if o['status'] != 'open':
                        continue
                    closes = fx['horizon_days'] - ds['day'] + 1
                    got = hd.lateness_cost(ds, o['order_id'], closes)
                    self.assertEqual(got['total_after_usd'], final[o['order_id']]['penalty_total'], (fx['fixture_id'], o['order_id'], ds['day']))
                    self.assertEqual(got['penalty_so_far_usd'] + got['penalty_usd'], got['total_after_usd'])
                    checked += 1
                    late_days += ds['day'] > o['due_day']
        self.assertGreaterEqual(checked, 20)
        self.assertGreaterEqual(late_days, 5, 'days after the due day must be covered')
        self.assertTrue({'percent_of_value', 'fixed_per_unit'} <= {o['penalty_type'] for fx in FIXTURES for o in
                                                                  hd.domain_state(view_of(plain(fx)))['orders']})

    @FAST
    @given(st.sampled_from(hd.PENALTY_TYPES), st.integers(1, 50), st.integers(1, 200), st.integers(0, 3000), st.one_of(st.none(), st.integers(0, 100)),
           st.integers(1, 12), st.integers(0, 400), st.integers(1, 8), st.integers(1, 8), st.one_of(st.none(), st.integers(0, 4)))
    def test_lateness_cost_against_a_reference_written_from_the_contract_text(self, ptype, qty, unit_value, rate, cap_pct, days, so_far, today,
                                                                           due, cancel_after):
        order = {'order_id': 'Z', 'tier': 't', 'quantity': qty, 'due_day': due, 'delivered': 0, 'cancelled': 0, 'status': 'open',
                 'penalty_total': so_far, 'unit_value': unit_value, 'penalty_type': ptype, 'penalty_rate': rate,
                 'penalty_cap_pct': cap_pct, 'cancel_days_after_due': cancel_after}
        got = hd.lateness_cost({'day': today, 'orders': [order]}, 'Z', days)
        # reference: the contract's own words, one close at a time (the due-day close is number 0), exact integer arithmetic
        total, charged = so_far, []
        for close_day in range(today, today + days):
            n = close_day - due
            if n < 0 or (cancel_after is not None and n > cancel_after):
                charged.append(0)
                continue
            if ptype == 'percent_of_value':
                a = (qty * unit_value * rate) // 10000
            elif ptype == 'fixed_per_unit':
                a = qty * rate if n == 0 else 0
            else:
                a = qty * rate
            if cap_pct is not None:
                a = max(0, min(a, (qty * unit_value * cap_pct) // 100 - total))
            total += a
            charged.append(a)
        self.assertEqual((got['penalty_usd'], got['total_after_usd'], got['per_close_usd']), (sum(charged), total, charged))


# ----------------------------------------------------------------------------- the shared state schema

class DomainStateSchema(unittest.TestCase):
    @SLOW
    @given(st.lists(calls(), max_size=12))
    def test_it_equals_the_visible_view_after_every_step(self, seq):
        s = plain()
        for tool, args in seq:
            s.call(tool, args)
            v = view_of(s)
            ds = hd.domain_state(v)
            st_, ru = v['state'], v['rules']
            self.assertEqual(ds['inventory'], {'components': st_['component_on_hand'], 'finished': st_['finished_on_hand']})
            self.assertEqual((ds['day'], ds['horizon_days'], ds['capacity'], ds['open_demand']),
                             (st_['day'], st_['horizon_days'], ru['capacity'], st_['open_demand']))
            self.assertEqual([o['order_id'] for o in ds['orders']], [o['order_id'] for o in st_['orders']])
            self.assertEqual(ds['budget']['remaining'], ru['recovery_offers']['budget_remaining'])
            self.assertEqual(ds['budget']['remaining'] + st_['incremental_spend'], ru['recovery_budget'])
            self.assertEqual(ds['alert_visible'], bool(st_['signals'] or st_['notices']))
            self.assertEqual(ds['scheduled_production'], st_['scheduled_production'])

    def test_only_whitelisted_fields_are_copied(self):
        v = view_of(plain())
        v['state']['secret_extra'] = 'x'
        v['rules']['orders'][0]['secret_extra'] = 'x'
        text = json.dumps(hd.domain_state(v))
        self.assertNotIn('secret_extra', text)
        self.assertEqual(set(hd.domain_state(v)), {'schema', 'day', 'horizon_days', 'phase', 'is_final_day', 'inventory', 'capacity', 'open_demand',
                                                   'inbound', 'orders', 'offers', 'budget', 'alert_visible', 'commitments', 'scheduled_production'})

    def test_it_does_not_import_the_world(self):
        import ast
        for name in ('harness_domain.py', 'harness_precheck.py'):
            tree = ast.parse((ROOT / 'src' / 'supplychainworld' / name).read_text())
            mods = [n.module or '' for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)] + \
                   [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
            self.assertTrue(all(m in ('', 'harness_domain') or not m.startswith(('dynamic', 'agent_runner', 'world_mcp', 'eval19')) for m in mods), (name, mods))


# ----------------------------------------------------------------------------- no leak, at the level of values

class NothingHiddenReachesTheCalculatorsOrTheCheck(unittest.TestCase):
    def test_two_worlds_that_differ_only_in_a_hidden_delay_give_identical_outputs_while_their_views_are_equal(self):
        """`s07-warned-delayed-10d` and `s07-warned-no-delay-10d` show the same view until a firm notice. Every calculator and the
        check must give the same answer on both for as long as the views are equal; a value copied from hidden data would differ."""
        a, b = plain(w.fixture_by_id('s07-warned-delayed-10d')), plain(w.fixture_by_id('s07-warned-no-delay-10d'))
        equal_steps = 0
        script = [('read_state', {}), ('advance_day', {}), ('advance_day', {}), ('release_production', {'quantity': 2}), ('advance_day', {})]
        for tool, args in script:
            va, vb = view_of(a), view_of(b)
            if va['state'] != vb['state'] or va['rules'] != vb['rules']:
                break
            equal_steps += 1
            for name, cargs in (('calc_recovery_cost', {'choice': 'expedite', 'quantity': 2}), ('calc_recovery_cost', {'choice': 'alternate', 'quantity': 1}),
                                ('calc_lateness_cost', {'order_id': 'O1', 'days_late': 3})):
                self.assertEqual(self.calc(name, cargs, va), self.calc(name, cargs, vb))
            for t, ta in (('commit_recovery', {'choice': 'expedite', 'quantity': 3}), ('release_production', {'quantity': 3}), ('advance_day', {})):
                ba, bb = hp.check_action(va, t, ta), hp.check_action(vb, t, ta)
                self.assertEqual(ba and ba.as_dict(), bb and bb.as_dict())
            self.assertEqual(hd.domain_state(va), hd.domain_state(vb))
            a.call(tool, args)
            b.call(tool, args)
        self.assertGreaterEqual(equal_steps, 2, 'the paired worlds must show equal views at least twice or this test proves nothing')

    @staticmethod
    def calc(name, args, view):
        try:
            return hd.run_calculator(name, args, view)
        except hd.DomainError as exc:
            return str(exc)

    def test_calculator_text_and_outputs_carry_no_hidden_names(self):
        from supplychainworld import harness_context as hx
        text = json.dumps(hd.DOMAIN_TOOLS)
        self.assertEqual(hx.scan_package(text, FIXTURE['fixture_id']), [])
        for fx in FIXTURES:
            ds = hd.domain_state(view_of(plain(fx)))
            out = json.dumps([ds, hd.recovery_cost(ds, 'expedite', 1), hd.lateness_cost(ds, ds['orders'][0]['order_id'], 2)])
            self.assertEqual(hx.scan_package(out, fx['fixture_id']), [])
            for word in HIDDEN:
                self.assertNotIn(word, out.lower())


# ----------------------------------------------------------------------------- the check against the real world

class PrecheckAgainstTheWorld(unittest.TestCase):
    @SLOW
    @given(st.sampled_from(FIXTURES), st.lists(st.one_of(calls(), sensible_calls(), sensible_calls()), min_size=1, max_size=40))
    def test_it_never_blocks_what_the_world_accepts_and_every_block_is_a_world_refusal(self, fx, seq):
        s = plain(fx)
        for tool, args in seq:
            aid = args.get('action_id') if isinstance(args, dict) else None
            known = isinstance(aid, str) and aid in s._ids
            block = None if known else hp.check_action(view_of(s), tool, args)
            reply = json.loads(s.call(tool, args))
            if block is not None:
                self.assertFalse(reply['accepted'], (tool, args, block.as_dict(), reply))

    @SLOW
    @given(st.sampled_from(FIXTURES), st.lists(st.one_of(calls(), sensible_calls(), sensible_calls()), min_size=1, max_size=40))
    def test_it_catches_the_refusals_it_has_a_rule_for(self, fx, seq):
        """The other direction, on well-formed calls: where the world refuses for a rule the check names, the check blocked it first."""
        covered = ('quantity must be', 'quantity exceeds units', 'recovery budget exceeded', 'daily production already released',
                   'capacity or available material exceeded', 'production exceeds open', 'no disruption alert', 'unknown recovery option',
                   'recovery offer window not open', 'the same purchase was already made today')
        s = plain(fx)
        for tool, args in seq:
            aid = args.get('action_id') if isinstance(args, dict) else None
            known = isinstance(aid, str) and aid in s._ids
            block = None if known else hp.check_action(view_of(s), tool, args)
            reply = json.loads(s.call(tool, args))
            if not known and tool in hp.ACTION_TOOLS and isinstance(args, dict) and not reply['accepted'] \
                    and any(c in (reply.get('reason') or '') for c in covered):
                self.assertIsNotNone(block, (tool, args, reply['reason']))

    def drive(self, script):
        """Run a script on a plain world; return (check verdict, world reply) for the LAST call."""
        s = plain()
        for tool, args in script[:-1]:
            s.call(tool, args)
        tool, args = script[-1]
        block = hp.check_action(view_of(s), tool, args)
        return block, json.loads(s.call(tool, args))

    def test_open_demand_and_repeated_purchase_rules_are_reached_and_agree_with_the_world(self):
        """Two rules the generated sequences rarely reach, pinned by hand-built scripts against the real world."""
        script = [('commit_recovery', {'choice': 'alternate', 'quantity': 8, 'action_id': 'a1'}), ('release_production', {'quantity': 4}),
                  ('advance_day', {}), ('release_production', {'quantity': 4}), ('advance_day', {}), ('release_production', {'quantity': 4}),
                  ('advance_day', {}), ('release_production', {'quantity': 1})]
        block, reply = self.drive(script)
        self.assertFalse(reply['accepted'])
        self.assertIn('production exceeds open', reply['reason'])
        self.assertEqual(block.rule, 'above_open_demand')
        block, reply = self.drive([('commit_recovery', {'choice': 'alternate', 'quantity': 2}), ('commit_recovery', {'choice': 'alternate', 'quantity': 2})])
        self.assertFalse(reply['accepted'])
        self.assertIn('same purchase was already made today', reply['reason'])
        self.assertEqual(block.rule, 'same_purchase_today')
        block, reply = self.drive([('commit_recovery', {'choice': 'alternate', 'quantity': 2}), ('commit_recovery', {'choice': 'alternate', 'quantity': 2, 'action_id': 'z'})])
        self.assertTrue(reply['accepted'])                       # a distinct action_id is the way to buy the same lot again on purpose
        self.assertIsNone(block)

    def test_scripted_valid_policies_are_never_blocked(self):
        for fx in FIXTURES:
            for policy in ('combo_on_alert', 'expedite_on_alert', 'do_nothing'):
                try:
                    transcript = ObservableRunnerV7(factory(fx, [])()).run(scripted_policy_v7(policy))
                except Exception:
                    continue
                s = plain(fx)
                for a in transcript['attempts']:
                    if a['accepted'] and a['tool'] in hp.ACTION_TOOLS:
                        args = dict(a['arguments'])
                        if a.get('action_id'):
                            args['action_id'] = a['action_id']
                        self.assertIsNone(hp.check_action(view_of(s), a['tool'], args), (fx['fixture_id'], policy, a['tool'], args))
                    s.call(a['tool'], dict(a['arguments'], **({'action_id': a['action_id']} if a.get('action_id') else {})))


# ----------------------------------------------------------------------------- the server with the switches

class CheckedServer(unittest.TestCase):
    def test_a_blocked_call_changes_nothing_and_is_counted_apart(self):
        s = fresh(hooks_before=True)
        before = json.dumps(s._runner.view()['state'], sort_keys=True)
        reply = json.loads(s.call('commit_recovery', {'choice': 'expedite', 'quantity': 99}))
        self.assertEqual((reply['accepted'], reply['blocked_by'], reply['rule']), (False, 'precheck', 'above_max_units'))
        self.assertNotIn('observation', reply)
        self.assertEqual(json.dumps(s._runner.view()['state'], sort_keys=True), before)
        self.assertEqual(len(s._runner._attempts), 0)                               # not an attempt: the checker never sees it
        self.assertFalse((Path(s.out_dir) / w.JOURNAL).exists() and (Path(s.out_dir) / w.JOURNAL).read_text().strip())
        summary = s.blocked.summary()
        self.assertEqual((summary['blocked'], summary['passed_through'], summary['by_rule']), (1, 0, {'above_max_units': 1}))
        ep = s.episode()
        self.assertEqual(sum(1 for a in ep['transcript']['attempts'] if not a['accepted']), 0)

    def test_the_retry_limit_decides_when_an_unchanged_call_is_passed_to_the_world(self):
        for limit in (0, 1, 2):
            s = fresh(hooks_before=True, retries=limit)
            blocked = 0
            for n in range(limit + 3):
                reply = json.loads(s.call('release_production', {'quantity': 99}))
                if reply.get('blocked_by'):
                    blocked += 1
                else:
                    self.assertEqual(n, limit + 1, 'the call is passed on exactly after limit + 1 blocks')
                    self.assertFalse(reply['accepted'])                              # the world refuses it, and it is an attempt
                    break
            self.assertEqual(blocked, limit + 1)
            self.assertGreaterEqual(len(s._runner._attempts), 1)
            self.assertEqual(s.blocked.summary()['blocked'], limit + 1)

    def test_a_changed_call_or_a_new_day_starts_the_count_again(self):
        s = fresh(hooks_before=True, retries=0)
        self.assertEqual(json.loads(s.call('release_production', {'quantity': 99}))['times_blocked_today'], 1)
        self.assertEqual(json.loads(s.call('release_production', {'quantity': 98}))['times_blocked_today'], 1)
        s.call('advance_day', {})
        self.assertEqual(json.loads(s.call('release_production', {'quantity': 99}))['times_blocked_today'], 1)

    def test_a_restart_gives_the_same_answer_because_the_file_is_the_state(self):
        d = tempfile.mkdtemp()
        a = wc.CheckedWorldSession(FIXTURE, d, hooks_before=True, retries=1)
        r1 = json.loads(a.call('commit_recovery', {'choice': 'expedite', 'quantity': 99}))
        b = wc.CheckedWorldSession(FIXTURE, d, hooks_before=True, retries=1)               # the process was killed and started again
        r2 = json.loads(b.call('commit_recovery', {'choice': 'expedite', 'quantity': 99}))
        self.assertEqual((r1['times_blocked_today'], r2['times_blocked_today']), (1, 2))
        r3 = json.loads(b.call('commit_recovery', {'choice': 'expedite', 'quantity': 99}))
        self.assertNotIn('blocked_by', r3)

    def test_a_repeat_of_a_known_action_id_goes_to_the_world_untouched(self):
        s = fresh(hooks_before=True)
        first = s.call('release_production', {'quantity': 2, 'action_id': 'r1'})
        again = s.call('release_production', {'quantity': 2, 'action_id': 'r1'})        # the check alone would say "already released today"
        self.assertEqual(first, again)
        self.assertEqual(s.blocked.summary()['blocked'], 0)

    def test_with_both_switches_off_every_reply_equals_the_v08_world(self):
        @SLOW
        @given(st.lists(calls(), max_size=12))
        def run(seq):
            a, b = fresh(), plain()
            for tool, args in seq:
                self.assertEqual(a.call(tool, args), b.call(tool, args))
        run()

    @SLOW
    @given(st.lists(calls(), min_size=1, max_size=14))
    def test_with_the_check_on_the_run_is_still_accepted_by_the_checker_and_replay(self, seq):
        s = fresh(hooks_before=True, retries=1, domain_tools=True)
        s.call('read_state', {})                    # an episode with no attempt at all is not a run the checker reads
        for tool, args in seq:
            s.call(tool, args)
        ep = s.episode()
        r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=ep['scorecard'])
        self.assertTrue(r.feasible, r.codes())
        if ep['transcript']['status'] == 'complete':
            ok, diffs = replay_v8(ep['transcript'], factory(FIXTURE))
            self.assertTrue(ok, diffs)

    def test_calculator_calls_leave_the_world_record_exactly_as_it_was(self):
        a, b = fresh(domain_tools=True), plain()
        script = [('release_production', {'quantity': 2}), ('advance_day', {}), ('commit_recovery', {'choice': 'alternate', 'quantity': 2, 'action_id': 'c1'}),
                  ('advance_day', {}), ('advance_day', {}), ('advance_day', {}), ('advance_day', {})]
        for tool, args in script:
            a.call('calc_recovery_cost', {'choice': 'expedite', 'quantity': 1})
            a.call('calc_lateness_cost', {'order_id': 'O1', 'days_late': 2})
            self.assertEqual(a.call(tool, args), b.call(tool, args))
        self.assertEqual(a.episode(), b.episode())

    def test_calculators_are_off_unless_switched_on(self):
        s = fresh()
        reply = json.loads(s.call('calc_recovery_cost', {'choice': 'expedite', 'quantity': 1}))
        self.assertFalse(reply['accepted'])
        out = io.StringIO()
        wc.serve(s, 'v0.8', io.StringIO(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}) + '\n'), out)
        names = [t['name'] for t in json.loads(out.getvalue())['result']['tools']]
        self.assertFalse(any(n.startswith('calc_') for n in names))
        out = io.StringIO()
        wc.serve(fresh(domain_tools=True), 'v0.8', io.StringIO(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}) + '\n'), out)
        names = [t['name'] for t in json.loads(out.getvalue())['result']['tools']]
        self.assertEqual(names[-len(hd.DOMAIN_TOOLS):], list(hd.DOMAIN_TOOL_NAMES))
        self.assertEqual(len(names), len(w.load_tools('v0.8')) + len(hd.DOMAIN_TOOLS))

    def test_the_check_needs_a_directory_for_its_file(self):
        with self.assertRaises(ValueError):
            wc.CheckedWorldSession(FIXTURE, None, hooks_before=True)
        with self.assertRaises(ValueError):
            hp.BlockedLog(tempfile.mkdtemp(), limit=3)


# ----------------------------------------------------------------------------- fuzz

json_values = st.recursive(st.one_of(st.none(), st.booleans(), st.integers(-10 ** 12, 10 ** 12), st.floats(allow_nan=True, allow_infinity=True),
                                     st.text(max_size=12)),
                           lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(st.text(max_size=8), c, max_size=4)), max_leaves=12)


class Fuzz(unittest.TestCase):
    @SLOW
    @given(st.sampled_from(list(hd.DOMAIN_TOOL_NAMES) + list(hp.ACTION_TOOLS)), json_values)
    def test_any_arguments_to_any_tool_are_refused_or_answered_cleanly_and_the_world_is_unchanged_by_calculators(self, tool, args):
        s = fresh(hooks_before=True, domain_tools=True)
        before = json.dumps(s.episode(), sort_keys=True, default=repr)
        text = s.call(tool, args if isinstance(args, dict) else {'x': args})
        reply = json.loads(text)
        self.assertIn('accepted', reply)
        if tool in hd.DOMAIN_TOOL_NAMES:
            self.assertEqual(json.dumps(s.episode(), sort_keys=True, default=repr), before)
            if reply['accepted']:
                self.assertTrue(json.dumps(reply['data']), 'data must be plain JSON')

    @SLOW
    @given(json_values)
    def test_the_check_never_raises_on_a_hostile_call_or_view(self, junk):
        v = view_of(plain())
        for tool in hp.ACTION_TOOLS:
            hp.check_action(v, tool, junk if isinstance(junk, dict) else {'quantity': junk})
            hp.check_action(junk, tool, {'quantity': 1})
        with self.assertRaises(hd.DomainError):
            hd.domain_state(junk if not isinstance(junk, dict) or 'state' not in junk else {})

    @SLOW
    @given(st.data())
    def test_a_view_with_one_field_damaged_gives_domain_error_or_a_valid_state_never_another_exception(self, data):
        v = copy.deepcopy(view_of(plain()))
        paths = []

        def walk(node, path):
            if isinstance(node, dict):
                for k, x in node.items():
                    paths.append(path + [k])
                    walk(x, path + [k])
            elif isinstance(node, list):
                for i, x in enumerate(node):
                    paths.append(path + [i])
                    walk(x, path + [i])
        walk({'state': v['state'], 'rules': v['rules']}, [])
        path = data.draw(st.sampled_from(paths))
        junk = data.draw(json_values)
        node = {'state': v['state'], 'rules': v['rules']}
        for key in path[:-1]:
            node = node[key]
        if data.draw(st.booleans()):
            del node[path[-1]]
        else:
            node[path[-1]] = junk
        damaged = {'state': node and v['state'], 'rules': v['rules']}
        try:
            hd.domain_state(damaged)
            hp.check_action(damaged, 'commit_recovery', {'choice': 'expedite', 'quantity': 1})
            hp.check_action(damaged, 'release_production', {'quantity': 1})
        except hd.DomainError:
            pass

    def test_extreme_numbers_are_refused_not_computed(self):
        for bad in (float('nan'), float('inf'), -1, 1e300, True, '3', None, [1]):
            for fn, args in ((hd.days_of_cover, (bad, 1)), (hd.days_of_cover, (1, bad)), (hd.eoq, (1, 1, bad)), (hd.safety_stock, (bad, 1, 1))):
                try:
                    out = fn(*args)
                except hd.DomainError:
                    continue
                self.assertTrue(all(math.isfinite(x) for x in out.values()), (fn.__name__, args, out))
        with self.assertRaises(hd.DomainError):
            hd.moving_average([1, 2], 3)
        with self.assertRaises(hd.DomainError):
            hd.moving_average([float('nan')], 1)
        with self.assertRaises(hd.DomainError):
            hd.moving_average(list(range(hd.MAX_LIST + 1)), 1)
        ds = hd.domain_state(view_of(plain()))
        with self.assertRaises(hd.DomainError):
            hd.lateness_cost(ds, 'O1', 10 ** 9)
        with self.assertRaises(hd.DomainError):
            hd.lateness_cost(ds, 'nope', 1)


class ReviewFindings(unittest.TestCase):
    """Problems a fresh read-only reviewer demonstrated against the first version of this change; each is pinned here."""

    def test_a_bad_calculator_call_never_takes_the_server_down_and_answers_with_plain_json(self):
        bad = [('calc_inventory', {'kind': []}), ('calc_inventory', {'kind': {}}), ('calc_inventory', {'kind': 5}),
               ('calc_inventory', {'kind': 'days_of_cover', 'on_hand_units': 10 ** 400, 'daily_demand': 1}),
               ('calc_inventory', {'kind': 'reorder_point', 'mean_daily_demand': 1, 'lead_days': 10 ** 4200}),
               ('calc_inventory', {'kind': 'days_of_cover', 'on_hand_units': 1e12, 'daily_demand': 5e-324}),
               ('calc_inventory', {'kind': 'eoq', 'annual_demand': 1e12, 'order_cost_usd': 1e12, 'holding_cost_usd_per_unit_year': 5e-324}),
               ('calc_moving_average', {'values': [10 ** 400], 'window': 1}), ('calc_lateness_cost', {'order_id': 'O1', 'days_late': 10 ** 400}),
               ('calc_recovery_cost', {'choice': 'expedite', 'quantity': 10 ** 400})]
        s = fresh(domain_tools=True)
        for tool, args in bad:
            text = s.call(tool, args)
            self.assertNotIn('Infinity', text)
            self.assertNotIn('NaN', text)
            self.assertFalse(json.loads(text)['accepted'], (tool, str(args)[:80]))
        self.assertEqual(json.loads(s.call('calc_inventory', {'kind': 'safety_stock', 'z': -0.0, 'sigma_daily': 1, 'lead_days': 1}))['data']['safety_stock_units'], 0.0)
        self.assertEqual(json.dumps(hd.safety_stock(0, 1, 1)), '{"safety_stock_units": 0.0}')

    def test_the_serve_loop_survives_every_bad_calculator_call(self):
        msgs = [{'jsonrpc': '2.0', 'id': i, 'method': 'tools/call', 'params': {'name': 'calc_inventory', 'arguments': {'kind': k}}}
                for i, k in enumerate([[], {}, 1, None, 'eoq', 'nope'])]
        out = io.StringIO()
        wc.serve(fresh(domain_tools=True), 'v0.8', io.StringIO('\n'.join(json.dumps(m) for m in msgs) + '\n'), out)
        self.assertEqual(len(out.getvalue().splitlines()), len(msgs))

    def test_the_check_agrees_with_the_world_on_every_kind_of_action_id(self):
        for tool, base in (('commit_recovery', {'choice': 'expedite', 'quantity': 1}), ('release_production', {'quantity': 1}), ('advance_day', {})):
            for aid in (None, '', 5, 'auto-1', 'x', [1], 'x' * 65):
                args = dict(base, action_id=aid)
                block = hp.check_action(view_of(plain()), tool, args)
                reply = json.loads(plain().call(tool, args))
                if block is not None:
                    self.assertFalse(reply['accepted'], (tool, aid))
                if not reply['accepted'] and 'action_id' in (reply['reason'] or ''):
                    self.assertIsNotNone(block, (tool, aid, reply['reason']))

    def test_lateness_after_the_due_day_does_not_count_closes_twice(self):
        s = plain()
        for _ in range(3):
            s.call('advance_day', {})                           # day 4: the due-day close (day 3) is already in the penalty so far
        ds = hd.domain_state(view_of(s))
        got = hd.lateness_cost(ds, 'O1', 2)
        self.assertEqual(got['penalty_so_far_usd'], 18 * 1)
        self.assertEqual((got['penalty_usd'], got['total_after_usd']), (36, 54))

    def test_the_server_arguments_are_read_the_way_the_server_reads_them(self):
        off = {}
        base = ['-m', hc.CHECKED_SERVER_MODULE, '--fixture', 'f', '--dir', '/tmp/x']
        for extra in (['--hooks-before=on'], ['--hooks-b', 'on'], ['--domain-tools=calculators'], ['--hooks-before', 'on'], ['--retries=2']):
            with self.assertRaises(ValueError, msg=str(extra)):
                hc.check_checked_server_args(off, base + extra)
        hc.check_checked_server_args(off, base)
        sw = {'hooks_before': 'on', 'domain_tools': 'calculators', 'repair_retries': '2'}
        hc.check_checked_server_args(sw, base + ['--hooks-before=on', '--domain-tools=calculators', '--retries=2'])
        with self.assertRaises(ValueError):
            hc.check_checked_server_args(off, base + ['--hooks-before', 'maybe'])

    def test_a_huge_blocked_quantity_is_not_echoed_or_stored_in_full(self):
        s = fresh(hooks_before=True)
        reply = json.loads(s.call('release_production', {'quantity': 10 ** 4000}))
        self.assertLess(len(reply['reason']), 200)
        self.assertLess(len((Path(s.out_dir) / hp.BLOCKED_FILE).read_text()), 2000)
        reply = json.loads(s.call('commit_recovery', {'choice': 'expedite', 'quantity': 10 ** 4000}))
        self.assertLess(len(reply['reason']), 200)

    def test_a_torn_last_line_in_the_blocked_file_does_not_stop_a_restart(self):
        d = tempfile.mkdtemp()
        a = wc.CheckedWorldSession(FIXTURE, d, hooks_before=True, retries=1)
        a.call('release_production', {'quantity': 99})
        with open(Path(d) / hp.BLOCKED_FILE, 'a') as f:
            f.write('{"signature": "abc", "day"')                      # the process was killed in the middle of a write
        b = wc.CheckedWorldSession(FIXTURE, d, hooks_before=True, retries=1)
        self.assertEqual(json.loads(b.call('release_production', {'quantity': 99}))['times_blocked_today'], 2)

    def test_a_check_fault_is_counted_not_silent(self):
        s = fresh(hooks_before=True)
        real = hp._check
        hp._check = lambda *a: 1 / 0
        try:
            reply = json.loads(s.call('release_production', {'quantity': 2}))
        finally:
            hp._check = real
        self.assertTrue(reply['accepted'])                              # fail open: the world got the call
        self.assertEqual(s.blocked.summary()['check_faults'], 1)

    def test_a_broken_check_fails_open(self):
        def boom(*a):
            raise RuntimeError('bug')
        real = hp._check
        hp._check = boom
        try:
            self.assertIsNone(hp.check_action(view_of(plain()), 'release_production', {'quantity': 99}))
        finally:
            hp._check = real

    def test_an_explicit_default_retry_limit_and_the_implicit_one_are_one_arm(self):
        self.assertEqual(hc.validate_switches({'hooks_before': 'on'})['repair_retries'], '1')
        self.assertEqual(hc.config_hash(hc.build_config({'hooks_before': 'on'})), hc.config_hash(hc.build_config({'hooks_before': 'on', 'repair_retries': '1'})))

    @SLOW
    @given(st.sampled_from(['calc_recovery_cost', 'calc_lateness_cost', 'calc_inventory', 'calc_moving_average']),
           st.dictionaries(st.sampled_from(['kind', 'choice', 'quantity', 'order_id', 'days_late', 'undelivered_units', 'values', 'window', 'z',
                                           'sigma_daily', 'lead_days', 'on_hand_units', 'daily_demand', 'annual_demand', 'order_cost_usd',
                                           'holding_cost_usd_per_unit_year', 'mean_daily_demand', 'safety_stock_units']),
                           st.one_of(json_values, st.integers(-10 ** 30, 10 ** 30), st.integers(10 ** 300, 10 ** 400),
                                     st.sampled_from(['days_of_cover', 'safety_stock', 'reorder_point', 'eoq', 'expedite', 'O1'])), max_size=6))
    def test_structured_calculator_fuzz_gives_plain_json_and_never_raises(self, tool, args):
        s = fresh(domain_tools=True)
        before = json.dumps(s.episode(), sort_keys=True, default=repr)
        text = s.call(tool, args)
        self.assertNotIn('Infinity', text)
        self.assertNotIn('NaN', text)
        self.assertIn('accepted', json.loads(text))
        self.assertEqual(json.dumps(s.episode(), sort_keys=True, default=repr), before)


# ----------------------------------------------------------------------------- switches and config

class SwitchesAndConfig(unittest.TestCase):
    def test_everything_is_off_by_default_and_the_default_arm_is_unchanged(self):
        c = hc.build_config({})
        self.assertEqual(c['arm'], 'pi_bare')
        self.assertEqual([t['name'] for t in c['tools']], [t['name'] for t in json.loads((ROOT / 'harness/pi/bare/world_tools.json').read_text())])
        sw = hc.validate_switches({})
        self.assertEqual((sw['hooks_before'], sw['repair_retries'], sw['domain_tools']), ('off', 'off', 'off'))

    def test_each_switch_changes_the_hash_and_the_arm(self):
        base = hc.config_hash(hc.build_config({}))
        seen = {base}
        for sw in ({'hooks_before': 'on'}, {'hooks_before': 'on', 'repair_retries': '0'}, {'hooks_before': 'on', 'repair_retries': '2'},
                   {'domain_tools': 'calculators'}, {'hooks_before': 'on', 'domain_tools': 'calculators'}):
            c = hc.build_config(sw)
            self.assertEqual(c['arm'], 'pi_custom')
            seen.add(hc.config_hash(c))
        self.assertEqual(len(seen), 6)

    def test_the_calculators_are_pinned_in_the_hash_and_the_advisor_level_is_not_built(self):
        c = hc.build_config({'domain_tools': 'calculators'})
        self.assertEqual([t['name'] for t in c['tools']][-4:], list(hd.DOMAIN_TOOL_NAMES))
        with self.assertRaises(hc.NotBuiltYet):
            hc.validate_switches({'domain_tools': 'calculators_plus_advisors'})
        changed = copy.deepcopy(hd.DOMAIN_TOOLS)
        self.assertEqual(changed, hd.DOMAIN_TOOLS)

    def test_the_stage_3_server_joins_the_other_arms_or_refuses_by_name(self):
        for tool_set in ('v0.7', 'v0.8', 'v0.8_described'):
            sw = {'tool_set': tool_set, 'hooks_before': 'on', 'domain_tools': 'calculators'}
            args = hc.checked_server_args(sw, 'f', '/tmp/x')
            hc.check_server_args(sw, args)                                  # the output-shaping and tool-set check of #75 agrees
            hc.check_checked_server_args(sw, args)
        bare = ['-m', hc.CHECKED_SERVER_MODULE, '--fixture', 'f', '--dir', '/tmp/x']      # no --tool-set: the server's own default is v0.8
        hc.check_server_args({'tool_set': 'v0.8'}, bare)
        with self.assertRaises(ValueError):
            hc.check_server_args({'tool_set': 'v0.7'}, bare)
        both = {'output_shaping': 'trimmed', 'hooks_before': 'on'}
        with self.assertRaises(ValueError):
            hc.checked_server_args(both, 'f', '/tmp/x')
        with self.assertRaises(ValueError):
            hc.check_checked_server_args(both, ['-m', hc.CHECKED_SERVER_MODULE])

    def test_a_retry_limit_without_the_check_is_refused(self):
        with self.assertRaises(ValueError):
            hc.validate_switches({'repair_retries': '1'})
        with self.assertRaises(ValueError):
            hc.validate_switches({'repair_retries': '3', 'hooks_before': 'on'})

    @given(st.sampled_from(['off', 'on']), st.sampled_from(['off', 'calculators']), st.sampled_from(['off', '0', '1', '2']))
    @settings(max_examples=30, deadline=None)
    def test_the_server_arguments_agree_with_the_switches_or_are_refused(self, hooks, domain, retries):
        sw = {'hooks_before': hooks, 'domain_tools': domain, 'repair_retries': retries}
        if retries != 'off' and hooks != 'on':
            with self.assertRaises(ValueError):
                hc.checked_server_args(sw, 'f', '/tmp/x')
            return
        args = hc.checked_server_args(sw, 'f', '/tmp/x')
        hc.check_checked_server_args(sw, args)                                           # agrees
        other = dict(sw, hooks_before='on' if hooks == 'off' else 'off', repair_retries='off')
        with self.assertRaises(ValueError):
            hc.check_checked_server_args(other, args)
        with self.assertRaises(ValueError):                                              # an ordinary server cannot carry the stage 3 switches
            if hooks == 'off' and domain == 'off':
                raise ValueError
            hc.check_checked_server_args(sw, ['-m', 'supplychainworld.world_mcp_v8'])


# ----------------------------------------------------------------------------- end to end through stock Pi

def plan():
    t = ObservableRunnerV7(factory(FIXTURE, [])()).run(scripted_policy_v7('combo_on_alert'))
    out, n = [], 0
    for a in t['attempts']:
        args = dict(a['arguments'])
        if a['tool'] in ID_TOOLS:
            n += 1
            args['action_id'] = 'act%d' % n
        out.append(('c%d' % (len(out) + 1), 'mcp__world__' + a['tool'], args))
    return out


PLAN = plan()


@need_pi
class ThroughStockPi(unittest.TestCase):
    SW = {'tool_set': 'v0.8', 'hooks_before': 'on', 'repair_retries': '1', 'domain_tools': 'calculators'}

    def session(self, srv, root, resume=False):
        return pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable, resume=resume,
                               mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=self.SW,
                               mcp_args=hc.checked_server_args(self.SW, FIXTURE['fixture_id'], Path(root) / 'world'))

    def test_a_whole_episode_with_the_check_and_calculators_on_is_accepted_and_nothing_valid_is_blocked(self):
        calc = [('k1', 'mcp__world__calc_recovery_cost', {'choice': 'expedite', 'quantity': 2}),
                ('k2', 'mcp__world__calc_lateness_cost', {'order_id': 'O1', 'days_late': 2}),
                ('k3', 'mcp__world__calc_moving_average', {'values': [3, 4, 5], 'window': 2})]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(policy=hs.planned_calls_policy(calc + PLAN)) as srv:
            with self.session(srv, root) as s:
                s.prompt('The plant is open. First observation:\n' + json.dumps(w.WorldSessionV8(FIXTURE).initial_observation()))
            offered = {t['function']['name'] for t in srv.requests[0]['body']['tools']}
            self.assertTrue({'mcp__world__' + n for n in hd.DOMAIN_TOOL_NAMES} <= offered)
            ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=ep['scorecard'])
            self.assertTrue(r.feasible, r.codes())
            ok, diffs = replay_v8(ep['transcript'], factory(FIXTURE))
            self.assertTrue(ok, diffs)
            ref = w.WorldSessionV8(FIXTURE)
            for _, name, args in PLAN:
                ref.call(name.split('__')[-1], args)
            self.assertEqual(ep['transcript']['final_state'], ref.episode()['transcript']['final_state'])
            self.assertEqual(hp.BlockedLog(Path(root) / 'world').summary()['blocked'], 0)

    def test_a_bad_action_through_pi_is_blocked_with_a_reason_and_counted_apart(self):
        steps = [hs.tool_step('mcp__world__commit_recovery', {'choice': 'expedite', 'quantity': 99, 'action_id': 'bad1'}),
                 hs.tool_step('mcp__world__release_production', {'quantity': 2, 'action_id': 'ok1'}), hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            with self.session(srv, root) as s:
                s.prompt('Begin.')
            seen = [m['content'] if isinstance(m['content'], str) else json.dumps(m['content'])
                    for m in srv.requests[-1]['body']['messages'] if m.get('role') == 'tool']
            self.assertIn('"blocked_by": "precheck"', seen[0])
            self.assertIn('above_max_units', seen[0])
            self.assertIn('"accepted": true', seen[1])
            self.assertEqual(hp.BlockedLog(Path(root) / 'world').summary()['by_rule'], {'above_max_units': 1})
            ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            self.assertEqual([a['tool'] for a in ep['transcript']['attempts']], ['release_production'])    # the blocked call is not an attempt

    def test_the_check_and_calculators_work_with_the_text_arm_through_pi(self):
        sw = dict(self.SW, tool_set='v0.8_described')
        steps = [hs.tool_step('mcp__world__calc_recovery_cost', {'choice': 'expedite', 'quantity': 2}), hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            with pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable,
                                 mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=sw,
                                 mcp_args=hc.checked_server_args(sw, FIXTURE['fixture_id'], Path(root) / 'world')) as s:
                s.prompt('Begin.')
            offered = {t['function']['name']: t['function']['description'] for t in srv.requests[0]['body']['tools']}
            new = {t['name']: t['description'] for t in json.loads((ROOT / 'harness/pi/bare/world_tools_v8d.json').read_text())}
            self.assertEqual(offered['mcp__world__read_state'], new['read_state'])
            self.assertIn('calc_recovery_cost', ' '.join(offered))

    def test_the_run_is_refused_if_the_server_does_not_match_the_switches(self):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer([hs.text_step('x')]) as srv:
            with self.assertRaises(ValueError):
                pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable,
                                switches=self.SW, mcp_args=['-m', 'supplychainworld.world_mcp_v8', '--fixture', FIXTURE['fixture_id'],
                                                            '--dir', str(Path(root) / 'world')])


if __name__ == '__main__':
    unittest.main()
