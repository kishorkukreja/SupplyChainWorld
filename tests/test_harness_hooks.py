"""Issue #76: hooks (after an action, end of day, on an error), permissions in code, and the harness fields of the trace.

Property tests first: replies are byte for byte the same with the hooks on or off (infrastructure switches must not change what the
model sees); the hook file is a function of the journal, so a restart, a torn file or a planted line gives the same lines; a tool
that is not granted is refused with a typed reply and changes nothing, whatever name or arguments arrive. Then fuzz over the raw
JSON-RPC line, a failing world for the error hook, a no-leak scan of every hook line, and the configuration (the switch changes the
hash, the tools and Pi's own `--exclude-tools` flag together). Then end to end through stock Pi with the stand-in model server.
No real model call, and no Node code of ours: the layer is Pi's own `--exclude-tools` plus Python.
"""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_context as hx
from supplychainworld import harness_domain as hd
from supplychainworld import harness_hooks as hh
from supplychainworld import harness_pi_runner as pr
from supplychainworld import harness_standin as hs
from supplychainworld import harness_trace as ht
from supplychainworld import tracing
from supplychainworld import world_mcp_checked as wc
from supplychainworld import world_mcp_hooked as wk
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v8 import replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_domain import sensible_calls
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = w.fixture_by_id('s07-sudden-5d')
SLOW = settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
FAST = settings(max_examples=80, deadline=None, suppress_health_check=list(HealthCheck))
HOOKS = dict(hooks_after=True, hooks_day_end=True, hooks_error=True)
HIDDEN = ('true_delay', 'hidden', 'answer_key', 'sealed', 'seed')


def mk(d=None, **kw):
    return wk.HookedWorldSession(FIXTURE, d or tempfile.mkdtemp(), **kw)


def errors_of(d):
    p = Path(d) / hh.ERRORS_FILE
    return p.read_text() if p.exists() else ''


def events_of(d):
    p = Path(d) / hh.EVENTS_FILE
    return p.read_text() if p.exists() else ''


class HooksDoNotChangeWhatTheModelSees(unittest.TestCase):
    @SLOW
    @given(st.lists(sensible_calls(), min_size=1, max_size=40))
    def test_replies_are_identical_with_all_hooks_on_or_off(self, seq):
        off, on = wc.CheckedWorldSession(FIXTURE, tempfile.mkdtemp()), mk(**HOOKS)
        for tool, args in seq:
            self.assertEqual(off.call(tool, dict(args)), on.call(tool, dict(args)))
        a, b = off.episode(), on.episode()
        self.assertEqual(a['transcript'], b['transcript'])

    @SLOW
    @given(st.lists(sensible_calls(), min_size=1, max_size=30))
    def test_everything_off_is_the_checked_server(self, seq):
        a, b = wc.CheckedWorldSession(FIXTURE, tempfile.mkdtemp()), mk()
        for tool, args in seq:
            self.assertEqual(a.call(tool, dict(args)), b.call(tool, dict(args)))
        self.assertEqual(events_of(b._dir), '')


class HookFileIsAFunctionOfTheJournal(unittest.TestCase):
    @SLOW
    @given(st.lists(sensible_calls(), min_size=1, max_size=30))
    def test_a_restart_writes_the_same_lines_again(self, seq):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        for tool, args in seq:
            s.call(tool, dict(args))
        live = events_of(d)
        self.assertEqual(events_of(d), live)
        again = mk(d, **HOOKS)                                  # a second server on the same directory replays the journal
        self.assertEqual(events_of(d), live)
        self.assertEqual(again.episode()['transcript'], s.episode()['transcript'])

    @SLOW
    @given(st.lists(sensible_calls(), min_size=2, max_size=25), st.sampled_from(['torn', 'planted', 'empty', 'missing']))
    def test_a_damaged_file_is_rebuilt_to_the_same_lines(self, seq, damage):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        for tool, args in seq:
            s.call(tool, dict(args))
        good, path = events_of(d), Path(d) / hh.EVENTS_FILE
        if damage == 'torn':
            path.write_text(good[:max(0, len(good) - 17)])
        elif damage == 'planted':
            path.write_text(good + '{"hook":"after","seq":999}\n')
        elif damage == 'empty':
            path.write_text('')
        else:
            path.unlink(missing_ok=True)
        mk(d, **HOOKS)
        self.assertEqual(events_of(d), good)

    @SLOW
    @given(st.lists(sensible_calls(), min_size=1, max_size=30))
    def test_one_after_line_per_call_that_reached_the_world_and_one_summary_per_closed_day(self, seq):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        for tool, args in seq:
            s.call(tool, dict(args))
        ev = [json.loads(x) for x in events_of(d).splitlines()]
        journal = [x for x in (Path(d) / w.JOURNAL).read_text().splitlines() if x.strip()]
        after = [e for e in ev if e['hook'] == 'after']
        self.assertEqual(len(after), len(journal))
        self.assertEqual([e['seq'] for e in after], list(range(len(journal))))
        closed = [e for e in after if e['tool'] == 'advance_day' and e['accepted'] and e['day_after'] != e['day_before']]
        self.assertEqual([e['day_closed'] for e in ev if e['hook'] == 'day_end'], [e['day_before'] for e in closed])
        for e in ev:
            if e['hook'] == 'day_end':
                self.assertEqual(e['calls'], e['accepted'] + e['refused'])

    def test_each_switch_writes_only_its_own_lines(self):
        for kw, kinds in ((dict(hooks_after=True), {'after'}), (dict(hooks_day_end=True), {'day_end'})):
            d = tempfile.mkdtemp()
            s = mk(d, **kw)
            s.call('release_production', {'quantity': 1})
            s.call('advance_day', {})
            self.assertEqual({json.loads(x)['hook'] for x in events_of(d).splitlines()}, kinds)


class NothingHiddenInAHookLine(unittest.TestCase):
    @SLOW
    @given(st.lists(sensible_calls(), min_size=1, max_size=30))
    def test_no_hook_line_names_a_hidden_field_or_the_fixture(self, seq):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        for tool, args in seq:
            s.call(tool, dict(args))
        text = events_of(d)
        self.assertEqual(hx.scan_package(text, FIXTURE['fixture_id']), [])
        for word in HIDDEN:
            self.assertNotIn(word, text.lower())

    def test_a_hook_line_is_bounded_whatever_the_call_carries(self):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        s.call('commit_recovery', {'choice': 'expedite', 'quantity': 1, 'action_id': 'x' * 5000})
        s.call('nonsense' * 500, {})
        for line in events_of(d).splitlines():
            self.assertLess(len(line), 3000)


class PermissionsAreEnforcedInCode(unittest.TestCase):
    def test_each_mode_grants_exactly_its_authorities(self):
        want = {'all': set(hh.AUTHORITY), 'read_commit': set(hh.AUTHORITY) - {'advance_day'},
                'read_only': {'read_state', 'read_recovery_offers', 'read_scorecard'}}
        for mode, tools in want.items():
            self.assertEqual({t for t in hh.AUTHORITY if hh.is_granted(t, mode)}, tools, mode)

    @FAST
    @given(st.sampled_from(['read_commit', 'read_only']), st.lists(sensible_calls(), min_size=1, max_size=30))
    def test_an_ungranted_tool_is_refused_and_changes_nothing(self, mode, seq):
        d = tempfile.mkdtemp()
        s, ref = mk(d, granted=mode), mk(granted=mode)          # the reference is the same mode and never makes the refused calls
        for tool, args in seq:
            reply = s.call(tool, dict(args))
            if hh.is_granted(tool, mode):
                self.assertEqual(reply, ref.call(tool, dict(args)))
            else:
                r = json.loads(reply)
                self.assertEqual((r['accepted'], r['refused_by']), (False, 'permissions'))
        self.assertEqual(s.episode()['transcript'], ref.episode()['transcript'])
        self.assertEqual(len((Path(d) / hh.REFUSALS_FILE).read_text().splitlines()) if (Path(d) / hh.REFUSALS_FILE).exists() else 0,
                         s.permission_refusals)

    @FAST
    @given(st.text(max_size=60), st.one_of(st.none(), st.integers(), st.text(max_size=20), st.lists(st.integers(), max_size=3),
                                           st.dictionaries(st.text(max_size=8), st.one_of(st.integers(), st.text(max_size=8)), max_size=4)))
    def test_an_unknown_tool_name_is_never_granted_and_never_crashes(self, name, args):
        s = mk(granted='all')
        r = json.loads(s.call(name, args if isinstance(args, dict) else {}))
        if name not in hh.AUTHORITY:
            self.assertEqual(r.get('refused_by'), 'permissions')

    @SLOW
    @given(st.sampled_from(['all', 'read_commit', 'read_only']), st.lists(st.one_of(
        st.binary(max_size=60), st.text(max_size=80), st.builds(json.dumps, st.dictionaries(st.text(max_size=6), st.one_of(
            st.none(), st.integers(), st.text(max_size=12), st.dictionaries(st.text(max_size=5), st.integers(), max_size=2)), max_size=4))),
        max_size=12))
    def test_garbage_json_rpc_lines_never_stop_the_server_or_unlock_a_tool(self, mode, lines):
        s = mk(granted=mode)
        inp = io.StringIO('\n'.join((l.decode('latin-1') if isinstance(l, bytes) else l).replace('\n', ' ') for l in lines) + '\n'
                          + json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}) + '\n'
                          + json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'advance_day', 'arguments': {}}}) + '\n')
        out = io.StringIO()
        wk.serve(s, 'v0.8', inp, out)
        replies = [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]
        listed = next(r['result']['tools'] for r in replies if r.get('id') == 1 and 'result' in r and 'tools' in r['result'])
        self.assertEqual({t['name'] for t in listed}, {t for t in hh.AUTHORITY if hh.is_granted(t, mode)})

    def test_a_non_dict_arguments_object_is_not_a_crash(self):
        s = mk(granted='all')
        out = io.StringIO()
        wk.serve(s, 'v0.8', io.StringIO(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                                    'params': {'name': 'read_state', 'arguments': [1, 2]}}) + '\n'), out)
        self.assertIn('result', json.loads(out.getvalue()))

    def test_the_calculators_need_read_and_are_listed_in_every_mode(self):
        for mode in ('all', 'read_commit', 'read_only'):
            s = mk(granted=mode, domain_tools=True)
            self.assertEqual({t['name'] for t in wk.listed_tools(s, 'v0.8')} & set(hh.AUTHORITY),
                             {t for t in hh.AUTHORITY if hh.is_granted(t, mode)})
            self.assertTrue({'calc_recovery_cost'} <= {t['name'] for t in wk.listed_tools(s, 'v0.8')})


class TheErrorHookIsAFixedRule(unittest.TestCase):
    SECRET = 'sk-or-SECRET-do-not-write-me'

    def failing(self, d, tool_names, times):
        s = mk(d, **HOOKS)
        real = wc.CheckedWorldSession.call
        state = {'n': 0}

        def call(self_, tool, arguments):
            if tool in tool_names and state['n'] < times:
                state['n'] += 1
                raise RuntimeError(TheErrorHookIsAFixedRule.SECRET)
            return real(self_, tool, arguments)
        wc.CheckedWorldSession.call = call
        self.addCleanup(setattr, wc.CheckedWorldSession, 'call', real)
        return s

    def test_a_read_that_fails_once_is_tried_again_and_answers(self):
        d = tempfile.mkdtemp()
        s = self.failing(d, {'read_state'}, 1)
        self.assertTrue(json.loads(s.call('read_state', {})))
        self.assertFalse(s.halted)
        ev = [json.loads(x) for x in errors_of(d).splitlines()]
        self.assertEqual([(e['tool'], e['action']) for e in ev], [('read_state', 'retry_once')])

    def test_a_read_that_fails_twice_stops_the_server_with_a_typed_reply(self):
        d = tempfile.mkdtemp()
        s = self.failing(d, {'read_state'}, 2)
        r = json.loads(s.call('read_state', {}))
        self.assertEqual(r['refused_by'], 'error_hook')
        self.assertTrue(s.halted)

    def test_an_action_that_fails_is_never_repeated_and_stops_the_server(self):
        d = tempfile.mkdtemp()
        s = self.failing(d, {'release_production'}, 1)
        r = json.loads(s.call('release_production', {'quantity': 1}))
        self.assertEqual(r['refused_by'], 'error_hook')
        for tool, args in (('read_state', {}), ('advance_day', {}), ('release_production', {'quantity': 1})):
            self.assertEqual(json.loads(s.call(tool, args))['refused_by'], 'error_hook')
        self.assertEqual((Path(d) / w.JOURNAL).read_text() if (Path(d) / w.JOURNAL).exists() else '', '')   # nothing was applied

    def test_a_restart_after_the_stop_continues_from_the_journal(self):
        d = tempfile.mkdtemp()
        s = self.failing(d, {'advance_day'}, 1)
        s.call('release_production', {'quantity': 1, 'action_id': 'a1'})
        s.call('advance_day', {})
        self.assertTrue(s.halted)
        restarted = mk(d, **HOOKS)
        self.assertFalse(restarted.halted)
        ref = mk(granted='all')
        ref.call('release_production', {'quantity': 1, 'action_id': 'a1'})
        self.assertEqual(restarted.episode()['transcript'], ref.episode()['transcript'])

    def test_only_the_exception_type_is_written_never_its_text(self):
        d = tempfile.mkdtemp()
        s = self.failing(d, {'read_state', 'advance_day'}, 5)
        s.call('read_state', {})
        s.call('advance_day', {})
        text = errors_of(d) + events_of(d)
        self.assertIn('RuntimeError', text)
        self.assertNotIn(self.SECRET, text)
        self.assertNotIn(self.SECRET, s.call('read_state', {}))

    def test_without_the_switch_an_error_is_not_caught(self):
        d = tempfile.mkdtemp()
        s = mk(d, hooks_after=True)
        real = wc.CheckedWorldSession.call
        wc.CheckedWorldSession.call = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('x'))
        self.addCleanup(setattr, wc.CheckedWorldSession, 'call', real)
        with self.assertRaises(RuntimeError):
            s.call('read_state', {})


class ReviewFindings(unittest.TestCase):
    """Problems a fresh reviewer found in the first version, each pinned."""

    def test_a_hook_file_that_cannot_be_written_never_reaches_the_call_or_doubles_an_attempt(self):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        real = open

        def failing(path, *a, **k):
            if 'hook_events' in str(path) and 'a' in (a[0] if a else k.get('mode', 'r')):
                raise OSError('disk full')
            return real(path, *a, **k)
        with mock.patch('builtins.open', failing):
            for tool, args in (('read_state', {}), ('release_production', {'quantity': 1, 'action_id': 'a1'}), ('advance_day', {})):
                self.assertTrue(json.loads(s.call(tool, args)))
        self.assertFalse(s.halted)
        self.assertGreaterEqual(s.hook_write_failures, 1)
        ref = mk(granted='all')
        for tool, args in (('read_state', {}), ('release_production', {'quantity': 1, 'action_id': 'a1'}), ('advance_day', {})):
            ref.call(tool, args)
        self.assertEqual(s.episode()['transcript'], ref.episode()['transcript'])
        again = mk(d, **HOOKS)                                                  # the journal and the world agree after a restart
        self.assertEqual(again.episode()['transcript'], s.episode()['transcript'])
        self.assertEqual(events_of(d).count('\n'), len(events_of(d).splitlines()))       # and the file is whole again

    def test_a_read_that_reached_the_world_before_failing_is_not_retried(self):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        real = w.WorldSessionV8._apply
        state = {'n': 0}

        def apply_then_fail(self_, tool, arguments):
            text = real(self_, tool, arguments)
            if tool == 'read_state' and state['n'] == 0:
                state['n'] += 1
                raise RuntimeError('after the runner')
            return text
        with mock.patch.object(w.WorldSessionV8, '_apply', apply_then_fail):
            r = json.loads(s.call('read_state', {}))
        self.assertEqual(r['refused_by'], 'error_hook')
        self.assertTrue(s.halted)
        self.assertEqual([json.loads(x)['action'] for x in errors_of(d).splitlines()], ['halted'])

    def test_error_lines_survive_a_restart(self):
        d = tempfile.mkdtemp()
        s = TheErrorHookIsAFixedRule().failing(d, {'read_state'}, 1)
        s.call('read_state', {})
        before = errors_of(d)
        self.assertTrue(before)
        mk(d, **HOOKS)
        self.assertEqual(errors_of(d), before)

    def test_the_final_day_gets_its_summary(self):
        d = tempfile.mkdtemp()
        s = mk(d, **HOOKS)
        for _ in range(FIXTURE['horizon_days']):
            s.call('advance_day', {})
        days = [json.loads(x) for x in events_of(d).splitlines() if '"day_end"' in x]
        self.assertEqual([x['day_closed'] for x in days], list(range(1, FIXTURE['horizon_days'] + 1)))

    def test_the_transcript_says_what_was_granted(self):
        for mode in ('all', 'read_commit', 'read_only'):
            s = mk(granted=mode)
            s.call('read_state', {})
            self.assertEqual(sorted(s.episode()['transcript']['granted_authority']), sorted(hh.granted_authorities(mode)))
        s = mk(granted='read_commit')
        s.call('release_production', {'quantity': 1})
        s.call('advance_day', {})                                                # refused by permissions
        ep = s.episode()
        r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=ep['scorecard'])
        self.assertTrue(r.feasible, r.codes())

    def test_a_json_rpc_line_with_odd_shapes_gets_a_reply_or_is_skipped_and_the_server_lives(self):
        lines = [{'method': 'tools/call', 'params': {'name': ['x']}, 'id': 1}, {'method': 'tools/call', 'params': [1], 'id': 2},
                 {'method': 'tools/call', 'params': 'x', 'id': 3}, {'method': 'tools/call', 'params': 7, 'id': 4},
                 {'method': 'tools/call', 'params': {'name': {'a': 1}, 'arguments': 3}, 'id': 5}, [1, 2], 'x', 5, None,
                 {'method': 'tools/call', 'params': {'name': 'read_state', 'arguments': None}, 'id': 9}]
        out = io.StringIO()
        wk.serve(mk(granted='all'), 'v0.8', io.StringIO('\n'.join(json.dumps(x) for x in lines) + '\n'), out)
        got = {json.loads(x).get('id') for x in out.getvalue().splitlines()}
        self.assertIn(9, got)
        self.assertFalse(hh.is_granted(['x'], 'all'))
        self.assertIsNone(hh.authority_of({'a': 1}))

    def test_initialize_with_odd_params_and_an_unwritable_hook_file_do_not_stop_the_server(self):
        out = io.StringIO()
        lines = [{'method': 'initialize', 'id': 1, 'params': [1]}, {'method': 'initialize', 'id': 2, 'params': 'x'},
                 {'method': 'initialize', 'id': 3}, {'method': 'tools/list', 'id': 4}]
        wk.serve(mk(granted='all'), 'v0.8', io.StringIO('\n'.join(json.dumps(x) for x in lines) + '\n'), out)
        self.assertEqual([json.loads(x)['id'] for x in out.getvalue().splitlines()], [1, 2, 3, 4])
        d = tempfile.mkdtemp()
        (Path(d) / (hh.EVENTS_FILE + '.tmp')).mkdir()                            # the rebuild cannot write its temp file
        s = mk(d, **HOOKS)
        self.assertGreaterEqual(s.hook_write_failures, 1)
        self.assertTrue(json.loads(s.call('read_state', {}))['accepted'])

    def test_a_calculator_name_is_unknown_when_the_calculators_are_off(self):
        d = tempfile.mkdtemp()
        s = mk(d, granted='all')
        r = json.loads(s.call('calc_inventory', {}))
        self.assertEqual(r['refused_by'], 'permissions')
        self.assertEqual(s.episode()['transcript']['attempts'], [])
        on = mk(granted='all', domain_tools=True)
        self.assertTrue(json.loads(on.call('calc_moving_average', {'values': [1, 2, 3], 'window': 2}))['accepted'])

    def test_the_refusal_file_is_capped_and_the_count_is_not(self):
        d = tempfile.mkdtemp()
        s = mk(d, granted='read_only')
        with mock.patch.object(hh, 'MAX_REFUSAL_LINES', 3):
            for _ in range(10):
                s.call('advance_day', {})
        self.assertEqual(len((Path(d) / hh.REFUSALS_FILE).read_text().splitlines()), 3)
        self.assertEqual(s.permission_refusals, 10)


class ConfigurationAndArguments(unittest.TestCase):
    def test_the_default_configuration_is_unchanged(self):
        base = hc.build_config({})
        self.assertEqual(base['flags'], hc.BARE_FLAGS)
        self.assertEqual(base['arm'], 'pi_bare')
        self.assertNotIn('permissions', base['switches'])                    # left out at its default so earlier hashes stay valid
        # the hash of the default arm on main before this issue (pinned regression: a change here changes every earlier comparison)
        self.assertEqual(hc.config_hash(base), '21c04af7095c274c45c60d2b0c1627639e7b7fb36635d686dcaee81dfab082a4')

    def test_a_permission_mode_changes_the_hash_the_tools_and_the_flag_together(self):
        base, ro = hc.build_config({}), hc.build_config({'permissions': 'read_only'})
        self.assertNotEqual(hc.config_hash(base), hc.config_hash(ro))
        self.assertEqual([t['name'] for t in ro['tools']], ['read_state', 'read_recovery_offers', 'read_scorecard'])
        i = ro['flags'].index('--exclude-tools')
        self.assertEqual(ro['flags'][i + 1], 'mcp__world__commit_recovery,mcp__world__release_production,mcp__world__advance_day')
        self.assertEqual(ro['arm'], 'pi_custom')

    def test_each_hook_switch_changes_the_hash_and_is_runnable(self):
        seen = {hc.config_hash(hc.build_config({}))}
        for n in hh_names():
            seen.add(hc.config_hash(hc.build_config({n: 'on'})))
        self.assertEqual(len(seen), 4)
        self.assertNotEqual(hc.config_hash(hc.build_config({'permissions': 'read_commit'})), hc.config_hash(hc.build_config({})))

    def test_the_arguments_must_match_the_switches(self):
        sw = {'permissions': 'read_commit', 'hooks_after': 'on', 'hooks_error': 'on'}
        args = hc.hooked_server_args(sw, FIXTURE['fixture_id'], '/tmp/x')
        hc.check_checked_server_args(sw, args)
        hc.check_server_args(sw, args)
        for flag, wrong in (('--granted', 'all'), ('--hooks-after', 'off'), ('--hooks-error', 'off'), ('--hooks-day-end', 'on')):
            bad = list(args)
            bad[bad.index(flag) + 1] = wrong
            with self.assertRaises(ValueError, msg=flag):
                hc.check_checked_server_args(sw, bad)
        with self.assertRaises(ValueError):
            hc.check_checked_server_args(sw, [a for a in args if a != '--granted' and a != 'read_commit'])
        with self.assertRaises(ValueError):                                 # the stage 3 server cannot carry the hooks switches
            hc.check_checked_server_args(sw, hc.checked_server_args({}, FIXTURE['fixture_id'], '/tmp/x'))
        with self.assertRaises(ValueError):                                 # nor can a plain world server
            hc.check_checked_server_args(sw, ['-m', 'supplychainworld.world_mcp_v8', '--fixture', 'f', '--dir', '/tmp/x'])
        with self.assertRaises(ValueError):                                 # trimmed output is not combined with this server
            hc.hooked_server_args(dict(sw, output_shaping='trimmed'), FIXTURE['fixture_id'], '/tmp/x')

    def test_the_hooks_server_with_everything_off_is_accepted_with_the_default_switches(self):
        hc.check_checked_server_args({}, hc.hooked_server_args({}, FIXTURE['fixture_id'], '/tmp/x'))

    def test_the_server_refuses_an_unknown_mode_or_flag(self):
        with self.assertRaises(SystemExit):
            wk.main(['--fixture', FIXTURE['fixture_id'], '--dir', tempfile.mkdtemp(), '--granted', 'root'])
        with self.assertRaises(ValueError):
            hh.granted_authorities('root')


def hh_names():
    return ['hooks_after', 'hooks_day_end', 'hooks_error']


class TraceFields(unittest.TestCase):
    def run_dir(self):
        d = tempfile.mkdtemp()
        s = mk(d, granted='read_commit', **HOOKS)
        s.call('release_production', {'quantity': 1})
        s.call('advance_day', {})
        s.call('advance_day', {})
        return d

    def test_the_block_holds_settings_counts_and_hashes_only(self):
        d = self.run_dir()
        cfg = hc.build_config({'permissions': 'read_commit', **{n: 'on' for n in hh_names()}})
        block = ht.harness_block(cfg, d)
        self.assertEqual(block['config_sha256'], hc.config_hash(cfg))
        self.assertEqual(block['hook_decisions'], {'after': 1})
        self.assertEqual(block['permission_refusals'], 2)
        self.assertEqual(block['blocked_attempts'], 0)
        self.assertEqual(hx.scan_package(json.dumps(block), FIXTURE['fixture_id']), [])

    def test_the_block_joins_a_trace_plan_without_changing_the_rest(self):
        plan = {'schema': tracing.PLAN_SCHEMA, 'tags': ['a'], 'root': {'metadata': {'k': 'v'}}, 'children': []}
        block = ht.harness_block(hc.build_config({'permissions': 'read_only'}), self.run_dir())
        out = ht.add_to_plan(plan, block)
        self.assertEqual(out['children'], plan['children'])
        self.assertEqual(out['root']['metadata']['k'], 'v')
        self.assertIn('sw:permissions=read_only', out['tags'])
        self.assertEqual(plan['tags'], ['a'])                                     # the input is not changed
        with self.assertRaises(ht.HarnessTraceLeak):
            ht.add_to_plan(plan, block, private_strings=(block['config_sha256'][:12],))

    def test_tracing_stays_off_by_default_and_the_block_never_holds_a_key(self):
        self.assertIsNone(tracing.tracing_client({}))                               # off unless SCW_LANGFUSE=1 and the keys are set
        self.assertIsNone(tracing.tracing_client({'LANGFUSE_PUBLIC_KEY': 'x', 'LANGFUSE_SECRET_KEY': 'y', 'LANGFUSE_BASE_URL': 'z'}))
        block = ht.harness_block(hc.build_config({}), tempfile.mkdtemp())
        self.assertNotIn('sk-', json.dumps(block))

    def test_a_missing_or_torn_log_is_not_a_crash(self):
        d = tempfile.mkdtemp()
        (Path(d) / hh.EVENTS_FILE).write_text('{"hook":"after"}\n{"hook":"af')
        self.assertEqual(ht.harness_block(hc.build_config({}), d)['hook_decisions'], {'after': 1})


@need_pi
class ThroughStockPi(unittest.TestCase):
    def session(self, srv, root, sw, resume=False):
        return pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable, resume=resume,
                               mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=sw,
                               mcp_args=hc.hooked_server_args(sw, FIXTURE['fixture_id'], Path(root) / 'world'))

    def test_pi_does_not_declare_a_tool_that_is_not_granted(self):
        sw = {'tool_set': 'v0.8', 'permissions': 'read_commit'}
        with tempfile.TemporaryDirectory() as root, hs.StandinServer([hs.text_step('done')]) as srv:
            with self.session(srv, root, sw) as s:
                s.prompt('Begin.')
                self.assertEqual(set(s.expected_request_tools()), {'mcp__world__' + t for t in hh.AUTHORITY if t != 'advance_day'})
            offered = {t['function']['name'] for t in srv.requests[0]['body']['tools']}
            self.assertEqual(offered, {'mcp__world__' + t for t in hh.AUTHORITY if t != 'advance_day'})

    def test_a_call_to_a_tool_that_was_never_declared_changes_nothing(self):
        sw = {'tool_set': 'v0.8', 'permissions': 'read_only'}
        steps = [hs.tool_step('mcp__world__advance_day', {}), hs.tool_step('mcp__world__read_state', {}), hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            with self.session(srv, root, sw) as s:
                s.prompt('Begin.')
            ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            self.assertEqual([a['tool'] for a in ep['transcript']['attempts']], ['read_state'])
            self.assertEqual(ep['transcript']['final_state'], w.WorldSessionV8(FIXTURE).episode()['transcript']['final_state'])

    def test_a_whole_episode_with_all_hooks_on_is_accepted_and_the_file_is_complete(self):
        sw = {'tool_set': 'v0.8', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on'}
        plan = [('p%d' % i, 'mcp__world__' + t, a) for i, (t, a) in enumerate(
            [('release_production', {'quantity': 2, 'action_id': 'r1'})] + [('advance_day', {'action_id': 'd%d' % i}) for i in range(1, 12)])]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(policy=hs.planned_calls_policy(plan)) as srv:
            with self.session(srv, root, sw) as s:
                s.prompt('The plant is open.')
            ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=ep['scorecard'])
            self.assertTrue(r.feasible, r.codes())
            ok, diffs = replay_v8(ep['transcript'], factory(FIXTURE))
            self.assertTrue(ok, diffs)
            ev = [json.loads(x) for x in events_of(Path(root) / 'world').splitlines()]
            self.assertEqual(len([e for e in ev if e['hook'] == 'after']), len(ep['transcript']['attempts']))
            self.assertGreaterEqual(len([e for e in ev if e['hook'] == 'day_end']), 1)
            same = mk(granted='all')
            for _, name, args in plan:
                same.call(name.split('__')[-1], args)
            self.assertEqual(ep['transcript']['final_state'], same.episode()['transcript']['final_state'])

    def test_the_hooks_do_not_change_what_the_model_is_sent(self):
        plan = [('p0', 'mcp__world__read_state', {}), ('p1', 'mcp__world__release_production', {'quantity': 2, 'action_id': 'r1'})]
        bodies = []
        for sw in ({'tool_set': 'v0.8'}, {'tool_set': 'v0.8', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on'}):
            with tempfile.TemporaryDirectory() as root, hs.StandinServer(policy=hs.planned_calls_policy(plan)) as srv:
                with self.session(srv, root, sw) as s:
                    s.prompt('Begin.')
                bodies.append([json.dumps({k: v for k, v in r['body'].items() if k != 'metadata'}, sort_keys=True).replace(root, 'ROOT')
                               for r in srv.requests])      # Pi names its working directory in the prompt; the run's own temp path is not a difference
        self.assertEqual(bodies[0], bodies[1])


if __name__ == '__main__':
    unittest.main()
