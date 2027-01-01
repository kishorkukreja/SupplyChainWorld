"""The propose-only world server (spec 4.2, acceptance H2 and H3): the model's Pi process has no tool that changes the world."""
import io
import json
import socket
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

from supplychainworld import world_mcp_proposer as wp

S = settings(max_examples=60, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
PLAY_TOOLS = {'commit_recovery', 'release_production', 'advance_day'}


class FakeWorld:
    def __init__(self):
        self.calls = []

    def play(self, tool, args):
        self.calls.append((tool, args))
        return {'tool': tool}


def run_serve(messages, call=None):
    out = io.StringIO()
    wp.serve(call or (lambda op, tool, args: json.dumps({'op': op, 'tool': tool, 'args': args})),
             stdin=io.StringIO(''.join(json.dumps(m) + '\n' for m in messages)), stdout=out)
    return [json.loads(x) for x in out.getvalue().splitlines()]


class ToolList(unittest.TestCase):
    def test_no_play_tool_is_offered(self):
        names = [t['name'] for t in wp.proposer_tools()]
        self.assertEqual(names, ['read_state', 'read_recovery_offers', 'read_scorecard', 'propose_move'])
        self.assertFalse(PLAY_TOOLS & set(names))

    def test_tools_list_over_the_wire_and_play_calls_are_refused(self):
        calls = []
        replies = run_serve([{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                             *[{'jsonrpc': '2.0', 'id': 10 + i, 'method': 'tools/call', 'params': {'name': n, 'arguments': {}}}
                               for i, n in enumerate(sorted(PLAY_TOOLS))]],
                            call=lambda *a: calls.append(a) or '{}')
        self.assertEqual([t['name'] for t in replies[0]['result']['tools']][-1], 'propose_move')
        for r in replies[1:]:
            self.assertTrue(r['result']['isError'])
        self.assertEqual(calls, [], 'a play tool name must never reach the manager')

    def test_propose_schema_is_closed(self):
        schema = wp.PROPOSE_SCHEMA
        self.assertIs(schema['additionalProperties'], False)
        self.assertEqual(set(schema['properties']), {'move', 'choice', 'quantity', 'reason', 'text'})

    def test_prompt_names_no_callable_play_tool_as_an_instruction(self):
        text = wp.system_prompt()
        self.assertIn('propose_move', text)
        self.assertIn('You cannot call those names', text)

    @given(st.text(max_size=40), st.one_of(st.none(), st.integers(), st.text(max_size=20), st.dictionaries(st.text(max_size=5), st.integers(), max_size=3)))
    @S
    def test_unknown_tool_names_never_reach_the_manager(self, name, args):
        calls = []
        replies = run_serve([{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}],
                            call=lambda *a: calls.append(a) or '{}')
        if name in {t['name'] for t in wp.proposer_tools()}:
            self.assertEqual(len(calls), 1)
        else:
            self.assertEqual(calls, [])
            self.assertTrue(replies[0]['result']['isError'])

    def test_garbage_lines_do_not_crash_the_loop(self):
        out = io.StringIO()
        wp.serve(lambda *a: '{}', stdin=io.StringIO('not json\n[]\n{"method": 5}\n\n{"jsonrpc":"2.0","id":3,"method":"ping"}\n'), stdout=out)
        self.assertIn('"id": 3', out.getvalue())


class InboxRules(unittest.TestCase):
    def test_first_proposal_wins_and_turn_closes(self):
        ib = wp.Inbox()
        self.assertFalse(ib.propose({'move': 'end_day'})['received'], 'no turn open')
        ib.open_turn()
        self.assertTrue(ib.propose({'move': 'buy'})['received'])
        self.assertFalse(ib.propose({'move': 'end_day'})['received'])
        self.assertEqual(ib.take(), (True, {'move': 'buy'}))
        self.assertEqual(ib.take(), (False, None))
        self.assertFalse(ib.propose({'move': 'end_day'})['received'])

    @given(st.lists(st.one_of(st.none(), st.integers(), st.text(max_size=8), st.dictionaries(st.text(max_size=4), st.integers(), max_size=2)), min_size=1, max_size=8))
    @S
    def test_only_the_first_value_is_kept(self, values):
        ib = wp.Inbox()
        ib.open_turn()
        got = [ib.propose(v)['received'] for v in values]
        self.assertEqual(got, [True] + [False] * (len(values) - 1))
        self.assertEqual(ib.take(), (True, values[0]))


def send(addr, msg, raw=None):
    host, port = addr.rsplit(':', 1)
    with socket.create_connection((host, int(port)), timeout=5) as s:
        s.sendall(raw if raw is not None else (json.dumps(msg) + '\n').encode())
        return json.loads(s.makefile('rb').readline())


class Bridge(unittest.TestCase):
    def setUp(self):
        self.world, self.inbox = FakeWorld(), wp.Inbox()
        self.bridge = wp.BridgeServer(self.world, self.inbox, 'tok')
        self.addCleanup(self.bridge.close)

    def test_reads_reach_the_world_and_only_the_three_read_tools(self):
        self.assertIn('read_state', send(self.bridge.address, {'token': 'tok', 'op': 'read', 'tool': 'read_state'})['text'])
        for tool in sorted(PLAY_TOOLS) + ['', 'propose_move', 'x']:
            self.assertEqual(send(self.bridge.address, {'token': 'tok', 'op': 'read', 'tool': tool, 'arguments': {}}), {'error': 'refused'})
        self.assertEqual([c[0] for c in self.world.calls], ['read_state'])

    def test_wrong_token_and_unknown_ops_are_refused(self):
        for msg in ({'token': 'bad', 'op': 'read', 'tool': 'read_state'}, {'op': 'read', 'tool': 'read_state'},
                    {'token': 'tok', 'op': 'play', 'tool': 'advance_day'}, {'token': 'tok', 'op': 'exec'}):
            self.assertEqual(send(self.bridge.address, msg), {'error': 'refused'})
        self.assertEqual(self.world.calls, [])
        self.assertEqual(send(self.bridge.address, None, raw=b'not json\n'), {'error': 'not JSON'})
        self.assertEqual(send(self.bridge.address, None, raw=b'[1]\n'), {'error': 'refused'})

    def test_propose_goes_to_the_inbox_and_never_to_the_world(self):
        self.inbox.open_turn()
        r = send(self.bridge.address, {'token': 'tok', 'op': 'propose', 'arguments': {'move': 'end_day'}})
        self.assertTrue(json.loads(r['text'])['received'])
        self.assertEqual(self.inbox.take(), (True, {'move': 'end_day'}))
        self.assertEqual(self.world.calls, [])

    def test_real_serve_loop_through_the_bridge(self):
        self.inbox.open_turn()
        out = io.StringIO()
        wp.serve(lambda op, tool, args: wp._ask(self.bridge.address, 'tok', op, tool, args),
                 stdin=io.StringIO(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'propose_move', 'arguments': {'move': 'pass'}}}) + '\n'),
                 stdout=out)
        self.assertIn('received', out.getvalue())
        self.assertEqual(self.inbox.take(), (True, {'move': 'pass'}))

    def test_unreachable_manager_is_a_clean_refusal(self):
        self.bridge.close()
        self.assertIn('could not be reached', wp._ask(self.bridge.address, 'tok', 'read', 'read_state', {}))



class HoldTheAnswer(unittest.TestCase):
    """The answer to a received proposal is held back, so Pi cannot send a follow-up request before the manager aborts the turn."""

    def _serve(self, lines, hold, text, wait=0.0):
        import time
        out = io.StringIO()
        wp.serve(lambda *a: text, stdin=io.StringIO(''.join(json.dumps(x) + '\n' for x in lines)), stdout=out, hold_propose=hold)
        time.sleep(wait)
        return [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]

    CALL = {'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call', 'params': {'name': 'propose_move', 'arguments': {'move': 'end_day'}}}
    RECEIVED = json.dumps({'received': True, 'note': 'x'})

    def test_a_received_proposal_is_not_answered_at_once(self):
        self.assertEqual(self._serve([self.CALL], 5.0, self.RECEIVED), [])

    def test_it_is_answered_after_the_hold_if_nothing_cancels_it(self):
        replies = self._serve([self.CALL], 0.05, self.RECEIVED, wait=0.0)
        self.assertLessEqual(len(replies), 1)

    def test_no_hold_means_an_immediate_answer(self):
        self.assertEqual(len(self._serve([self.CALL], 0.0, self.RECEIVED)), 1)

    def test_a_proposal_that_was_not_received_is_answered_at_once(self):
        self.assertEqual(len(self._serve([self.CALL], 5.0, json.dumps({'received': False, 'note': 'x'}))), 1)

    def test_a_read_is_never_held(self):
        read = {'jsonrpc': '2.0', 'id': 8, 'method': 'tools/call', 'params': {'name': 'read_state', 'arguments': {}}}
        self.assertEqual(len(self._serve([read], 5.0, '{}')), 1)

    def test_a_cancelled_call_is_never_answered_late(self):
        cancel = {'jsonrpc': '2.0', 'method': 'notifications/cancelled', 'params': {'requestId': 7}}
        self.assertEqual(self._serve([self.CALL, cancel], 0.05, self.RECEIVED, wait=0.2), [])

    def test_the_inbox_calls_back_once_for_the_first_proposal_only(self):
        inbox, seen = wp.Inbox(), []
        inbox.on_proposal = lambda: seen.append(1)
        inbox.open_turn()
        inbox.propose({'move': 'end_day'})
        inbox.propose({'move': 'pass'})
        self.assertEqual(seen, [1])

    def test_a_failing_callback_does_not_lose_the_proposal(self):
        inbox = wp.Inbox()
        inbox.on_proposal = lambda: 1 / 0
        inbox.open_turn()
        self.assertTrue(inbox.propose({'move': 'end_day'})['received'])
        self.assertEqual(inbox.take(), (True, {'move': 'end_day'}))


if __name__ == '__main__':
    unittest.main()
