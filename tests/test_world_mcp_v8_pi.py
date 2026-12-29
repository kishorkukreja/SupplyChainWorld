"""Issue #108: stock Pi against the real S01 world with the v0.8 tool contract (an action_id on every action tool) over MCP, with the stand-in model.

Kill Pi at random points, resume, and check the world's own record with the independent checker and replay.
Needs Node and harness/pi/node_modules (see test_harness_pi_runtime.py); skips without them unless SCW_REQUIRE_PI=1.
No real model call. The stand-in model plays a scripted policy's calls, asking again when it gets "No result provided".
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_pi_runner as pr
from supplychainworld import harness_standin as hs
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v7 import ObservableRunnerV7, scripted_policy_v7
from supplychainworld.agent_runner_v8 import ID_TOOLS, replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = w.fixture_by_id('s07-sudden-5d')
SLOW = settings(max_examples=5, deadline=None, suppress_health_check=list(HealthCheck))


def plan():
    """The calls of the scripted combo policy, with a distinct action_id on every commitment, as Pi tool calls."""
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
KEYED = [p for p in PLAN if p[1].split('__')[-1] in ID_TOOLS]
assert {p[1].split('__')[-1] for p in KEYED} == set(ID_TOOLS), 'the plan must key all three action tools'


def start(srv, root, resume):
    env = {'PYTHONPATH': str(ROOT / 'src')}
    return pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), resume=resume,
                           mcp_command=sys.executable, mcp_env=env, switches={'tool_set': 'v0.8'},
                           mcp_args=['-m', 'supplychainworld.world_mcp_v8', '--fixture', FIXTURE['fixture_id'],
                                     '--dir', str(Path(root) / 'world')])


def first_prompt():
    return 'The plant is open. First observation:\n' + json.dumps(w.WorldSessionV8(FIXTURE).initial_observation())


@need_pi
class RealWorldThroughPi(unittest.TestCase):
    def check_record(self, root):
        ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
        r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'],
                       scorecard=ep['scorecard'])
        self.assertTrue(r.feasible, r.codes())
        ok, diffs = replay_v8(ep['transcript'], factory(FIXTURE))
        self.assertTrue(ok, diffs)
        return ep

    def same_as_uninterrupted(self, ep):
        s = w.WorldSessionV8(FIXTURE)
        for _, name, args in PLAN:
            s.call(name.split('__')[-1], args)
        ref = s.episode()
        self.assertEqual(ep['transcript']['final_state'], ref['transcript']['final_state'])
        self.assertEqual(ep['scorecard'], ref['scorecard'])
        self.assertEqual(ep['history'], ref['history'])

    def test_an_uninterrupted_episode_through_pi_is_valid_and_complete(self):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(policy=hs.planned_calls_policy(PLAN)) as srv:
            with start(srv, root, False) as s:
                s.prompt(first_prompt())
            ep = self.check_record(root)
            self.assertEqual(ep['transcript']['status'], 'complete')
            self.assertEqual(len(ep['transcript']['attempts']), len(PLAN))
            self.same_as_uninterrupted(ep)

    @SLOW
    @given(st.lists(st.integers(min_value=1, max_value=60), min_size=1, max_size=2))
    def test_every_keyed_call_on_all_three_tools_is_applied_once_under_kills(self, kill_points):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(policy=hs.planned_calls_policy(PLAN)) as srv:
            resume = False
            for k in kill_points:
                s = start(srv, root, resume).__enter__()
                try:
                    s.command({'type': 'prompt', 'message': 'Carry on.' if resume else first_prompt()})
                    s._wait(lambda: len(s.events) >= k or any(e['type'] == 'agent_settled' for e in s.events), 'kill point')
                except pr.PiError:
                    pass
                s.kill()
                resume = True
            with start(srv, root, resume) as s:
                s.prompt('Carry on.')
            ep = self.check_record(root)
            for _, _, args in KEYED:
                used = [a for a in ep['transcript']['attempts'] if a['action_id'] == args['action_id']]
                self.assertEqual(len(used), 1, (kill_points, args['action_id']))
            self.same_as_uninterrupted(ep)


if __name__ == '__main__':
    unittest.main()
