"""S01 v0.9: fuzz tests. Junk `days`, junk rate-card tables, junk statements and junk cancelled_by never crash the world or
the checker, never change state when refused, and are never reported clean."""
import unittest
from copy import deepcopy

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import dynamic_verifier_v9 as vf9
from support.s01_v9 import V9

FIXTURE = next(f for f in V9.fixtures() if f['fixture_id'] == 's09-multitier-cancel-10d')
SCENARIO, HORIZON = FIXTURE['scenario'], FIXTURE['horizon_days']

scalars = st.one_of(st.none(), st.booleans(), st.integers(-10 ** 9, 10 ** 9), st.floats(allow_nan=True, allow_infinity=True),
                    st.text(max_size=12), st.binary(max_size=4).map(repr))
junk = st.recursive(scalars, lambda c: st.one_of(st.lists(c, max_size=3), st.dictionaries(st.text(max_size=5), c, max_size=3)),
                    max_leaves=6)


def valid_transcript():
    runner = V9.runner(SCENARIO, HORIZON)
    calls = iter([{'tool': 'read_state', 'arguments': {}}, {'tool': 'advance_day', 'arguments': {'days': 2}},
                  {'tool': 'commit_recovery', 'arguments': {'choice': 'expedite', 'quantity': 1}},
                  {'tool': 'advance_day', 'arguments': {'days': 3}}])
    return runner.run(lambda o: next(calls, None))


BASE = valid_transcript()


class JunkDays(unittest.TestCase):
    @given(junk)
    @settings(max_examples=150)
    def test_any_days_value_is_refused_or_accepted_cleanly_and_a_refusal_changes_nothing(self, value):
        runner = V9.runner(SCENARIO, HORIZON)
        before = deepcopy(runner._world.snapshot())
        rec = runner.attempt({'tool': 'advance_day', 'arguments': {'days': value}})
        if rec['accepted']:
            self.assertTrue(type(value) is int and value >= 1)
            closes = [e for e in runner._world.history() if e['kind'] == 'day_close']
            self.assertEqual(rec['result']['days_advanced'], len(closes))
        else:
            self.assertEqual(runner._world.snapshot(), before)
            self.assertTrue(rec['reason'])

    @given(junk)
    @settings(max_examples=100)
    def test_junk_arguments_and_action_ids_never_crash_the_runner(self, value):
        runner = V9.runner(SCENARIO, HORIZON)
        for call in ({'tool': 'advance_day', 'arguments': value}, {'tool': 'advance_day', 'arguments': {'days': 1}, 'action_id': value},
                     {'tool': 'advance_day', 'arguments': {'days': 1, value if isinstance(value, str) else 'k': 1}}):
            runner.attempt(call)

    @given(junk)
    @settings(max_examples=100)
    def test_the_checker_never_crashes_on_a_junk_days_record_and_never_calls_a_changed_one_clean(self, value):
        bad = deepcopy(BASE)
        spot = next(a for a in bad['attempts'] if a['tool'] == 'advance_day')
        spot['arguments'] = {'days': value}
        found = vf9.verify_observations(SCENARIO, bad, horizon_days=HORIZON)
        if value != 2:
            self.assertTrue(found)                         # the record no longer matches what the ledger closes


class JunkTables(unittest.TestCase):
    PATHS = ('rate_card_expedite', 'rate_card_alternate', 'today_expedite', 'today_alternate', 'conventions', 'orders')

    @given(st.sampled_from(PATHS), junk)
    @settings(max_examples=200)
    def test_junk_in_a_shown_table_never_crashes_the_checker_and_is_never_clean(self, path, value):
        t = deepcopy(valid_transcript())
        first = t['attempts'][0]['observation']
        self.assertEqual(first['mode'], 'full')
        rules, state = first['rules'], first['state']
        offers = rules['recovery_offers']                       # this fixture shows offers from the first view
        holder, key = {'conventions': (rules, 'conventions'), 'orders': (state, 'orders'),
                       'rate_card_expedite': (offers['expedite'], 'rate_card'),
                       'rate_card_alternate': (offers['alternate'], 'rate_card'),
                       'today_expedite': (offers['expedite'], 'today'),
                       'today_alternate': (offers['alternate'], 'today')}[path]
        if holder[key] == value:
            return
        holder[key] = value
        self.assertTrue(vf9.verify_observations(SCENARIO, t, horizon_days=HORIZON))

    @given(junk)
    @settings(max_examples=100)
    def test_junk_conventions_alone_are_reported(self, value):
        problems = vf9.check_conventions(value)
        self.assertTrue(problems or (isinstance(value, dict) and isinstance(value.get('statements'), dict)
                                     and all(value['statements'].get(k) == v for k, v in vf9.REQUIRED_STATEMENTS.items())))

    @given(junk)
    @settings(max_examples=100)
    def test_junk_offers_alone_never_crash_and_are_reported(self, value):
        runner = V9.runner(SCENARIO, HORIZON)
        cfg = vf9._config(SCENARIO)
        led = vf9._LedgerV9(cfg, HORIZON)
        self.assertTrue(vf9.check_recovery_offers(cfg, led, value))


if __name__ == '__main__':
    unittest.main()
