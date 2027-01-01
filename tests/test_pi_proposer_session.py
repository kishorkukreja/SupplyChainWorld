"""The one-move rule through the real stock Pi (spec 4.2, acceptance H2): a stand-in model behind real Pi, the manager's loop and the propose-only world.

Needs Node and `npm ci --ignore-scripts` in harness/pi (skips without them; fails under SCW_REQUIRE_PI=1). No real model, key or network.
Says nothing about model ability: the model is a scripted stand-in.
"""
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import support  # noqa: F401
from supplychainworld import episode_grade as eg
from supplychainworld import v1_livelog as ll
from supplychainworld import harness_manager as hmg
from supplychainworld import harness_standin as hs
from supplychainworld import v1_turn_loop as tl
from supplychainworld import pi_proposer_session as ps
from supplychainworld import world_mcp_proposer as wp
from supplychainworld import world_mcp_v9 as w9
from test_harness_pi_runtime import need_pi

DECISIONS = hmg.load_decisions(hmg.MANAGER_DIR / 'decisions_s01_v2.json')
PI_TOOLS = {'mcp__world__read_state', 'mcp__world__read_recovery_offers', 'mcp__world__read_scorecard', 'mcp__world__propose_move'}
PLAY = ('commit_recovery', 'release_production', 'advance_day')


class CountingPort(tl.SessionPort):
    def __init__(self, session):
        super().__init__(session)
        self.plays = []

    def play(self, tool, arguments):
        self.plays.append((tool, dict(arguments)))
        return super().play(tool, arguments)


def last_role(req):
    msgs = req.get('messages') or []
    return msgs[-1].get('role') if msgs else None


def proposing_policy(move=None, greedy=False):
    """After a tool result: stop. Otherwise propose. `greedy` first tries to call a play tool Pi does not offer."""
    state = {'n': 0}

    def policy(req):
        state['n'] += 1
        if last_role(req) == 'tool':
            return hs.text_step('done')
        if greedy and state['n'] % 2 == 1:
            return hs.tool_step('mcp__world__advance_day', {'days': 1})
        return hs.tool_step('mcp__world__propose_move', move or {'move': 'end_day'})
    return policy


def drive(policy, fixture='s09-sudden-5d'):
    out = tempfile.mkdtemp(prefix='scw-prop-')
    session = w9.WorldSessionV9(w9.fixture_by_id(fixture), out)
    port = CountingPort(session)
    inbox, sink = wp.Inbox(), ll.MemorySink()
    holder = {}

    class Reader:       # the model's reads come from the manager's copy, never from the world (the world counts every call against the day's limit)
        def play(self, tool, args):
            return holder['loop'].read(tool, args)
    with hs.StandinServer(policy=policy) as srv, wp.BridgeServer(Reader(), inbox, uuid.uuid4().hex) as bridge:
        with ps.ProposerPiSession(base_url=srv.base_url, model_id=hs.MODEL_ID, bridge_addr=bridge.address, bridge_token=bridge.token,
                                  workdir=tempfile.mkdtemp(prefix='scw-prop-pi-'), timeout=120) as pi:
            loop = holder['loop'] = tl.TurnLoop(ps.PiModelPort(pi, inbox), port, DECISIONS, ll.LogWriter(sink))
            summary = loop.run()
            config_tools = {t['name'] for t in pi.config['tools']}
        session._write_episode()
        requests = list(srv.requests)
    return summary, port, sink, out, requests, config_tools


@need_pi
class RealPi(unittest.TestCase):
    def test_model_sees_no_play_tool_and_only_the_manager_plays(self):
        summary, port, sink, out, requests, config_tools = drive(proposing_policy())
        self.assertTrue(requests)
        for r in requests:
            offered = {t['function']['name'] for t in r['body'].get('tools', [])}
            self.assertEqual(offered, PI_TOOLS, 'the model must be offered exactly the three read tools and propose_move')
            self.assertFalse([n for n in offered if n.split('__')[-1] in PLAY])
        self.assertEqual(config_tools, {n.split('__')[-1] for n in PI_TOOLS})
        self.assertEqual(summary['stop'], 'complete')
        self.assertEqual(ll.audit(sink.lines), [])
        self.assertTrue(port.plays)
        for tool, args in port.plays:
            self.assertIn(tool, PLAY)
            self.assertIn('action_id', args)
        self.assertIsInstance(eg.grade_episode('s09-sudden-5d', Path(out) / 'episode.json'), dict)

    def test_a_call_to_a_play_tool_name_reaches_no_world(self):
        summary, port, sink, out, requests, _ = drive(proposing_policy(greedy=True))
        self.assertEqual(summary['stop'], 'complete')
        # every play the world saw was made by the manager, and each has a logged intent first
        self.assertEqual(len(port.plays), sum(1 for e in ll.parse(sink.lines)[0] if e['kind'] == 'play_intent'))
        self.assertEqual(ll.audit(sink.lines), [])

    def test_the_turn_ends_at_the_proposal(self):
        summary, port, sink, out, requests, _ = drive(proposing_policy())
        proposals = sum(1 for e in ll.parse(sink.lines)[0] if e['kind'] == 'proposal')
        # No request may follow a proposal: the server holds the answer to propose_move, so Pi has nothing to send a follow-up on. Before the hold, about 1 turn in 8
        # on a loaded machine sent one more (the whole conversation again, billed), and the count here differed from the server's by one.
        self.assertEqual(len(requests), summary['model_requests'])
        self.assertFalse([r for r in requests if last_role(r['body']) == 'tool' and 'propose_move' in str(r['body']['messages'][-2:])])
        self.assertGreaterEqual(proposals, 1)


    def test_no_request_follows_a_proposal_even_on_a_loaded_machine(self):
        import os
        import subprocess
        burners = [subprocess.Popen([sys.executable, '-c', 'while True: pass']) for _ in range(max(4, (os.cpu_count() or 2) * 2))]
        try:
            for _ in range(2):
                summary, port, sink, out, requests, _ = drive(proposing_policy())
                self.assertEqual(len(requests), summary['model_requests'])
                self.assertFalse([r for r in requests if last_role(r['body']) == 'tool'])
        finally:
            for b in burners:
                b.kill()


if __name__ == '__main__':
    unittest.main()
