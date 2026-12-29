"""Issue #58: a whole episode through the real runner (stock Pi), the real S01 world over MCP, the shim's request hook, the
independent checker and replay. The model is a mock at the network edge. No real model call.
Needs Node and harness/pi/node_modules; skips without them unless SCW_REQUIRE_PI=1.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_context as hx
from supplychainworld import harness_model_shim as hm
from supplychainworld import harness_pi_runner as pr
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v7 import ObservableRunnerV7, scripted_policy_v7
from supplychainworld.agent_runner_v8 import replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_model_shim import Edge, reply
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = w.fixture_by_id('s07-sudden-5d')
MODEL = 'vendor/model-a:free'
T = ObservableRunnerV7(factory(FIXTURE, [])()).run(scripted_policy_v7('combo_on_alert'))
PLAN = [('c%d' % (i + 1), 'mcp__world__' + a['tool'], a['arguments']) for i, a in enumerate(T['attempts'])]


def edge_for(plan):
    def answer(req, n):
        usage = {'prompt_tokens': 5, 'completion_tokens': 1}
        if n <= len(plan):
            cid, name, args = plan[n - 1]
            return reply(calls=[{'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}], usage=usage)
        return reply(content='done', usage=usage)
    return Edge(answer)


def session(front, root, switches):
    return pr.PiRpcSession(base_url=front.base_url, model_id=MODEL, workdir=str(Path(root) / 'w'), api_key=front.token, guard=front,
                           mcp_command=sys.executable, mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=switches, timeout=90,
                           mcp_args=hc.world_server_args(switches, FIXTURE['fixture_id'], Path(root) / 'world'))


def tool_results(events):
    """The text of every tool result Pi gave the model, in order."""
    out = []
    for e in events:
        if e.get('type') == 'message_end' and (e.get('message') or {}).get('role') == 'toolResult':
            out.append(''.join(c.get('text', '') for c in e['message'].get('content', []) if isinstance(c, dict)))
    return out


@need_pi
class EpisodeThroughPi(unittest.TestCase):
    def run_episode(self, root, switches, plan=PLAN, prompt=None):
        support.fresh_ledger()
        log = hx.PackageLog(Path(root) / 'packages.jsonl', FIXTURE['fixture_id'])
        builder = hx.ContextBuilder(switches, log=log, fixture_id=FIXTURE['fixture_id'])
        builder.observe(w.WorldSessionV8(FIXTURE).initial_observation())
        edge = edge_for(plan)
        ledger = tempfile.mkdtemp()
        shim = hm.ModelShim(hm.Plan([{'id': MODEL, 'provider': 'openrouter'}]), {'openrouter': edge},
                            keys={'openrouter': 'real-key-held-by-python'}, min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
        with hm.ShimServer(shim, request_hook=log.request_hook) as front:
            with session(front, root, switches) as s:
                try:
                    events = s.prompt(prompt if prompt is not None else builder.first_prompt())
                except pr.PiError:
                    events = s.events
                record = s.run_record()
        return builder, log, edge, events, record

    def read_log(self, root):
        return [json.loads(line) for line in (Path(root) / 'packages.jsonl').read_text().splitlines()]

    def test_a_whole_episode_with_the_v08_package_is_checked_replayed_and_leak_free(self):
        sw = {'state_record': 'on', 'context_package': 'v0.8_package', 'tool_set': 'v0.8'}
        with tempfile.TemporaryDirectory() as root:
            builder, log, edge, events, record = self.run_episode(root, sw)
            self.assertTrue(record['valid'], record.get('invalid_reasons'))
            self.assertEqual(len(edge.requests), len(PLAN) + 1)
            # the checker and replay accept the world's own record
            ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=ep['scorecard'])
            self.assertTrue(r.feasible, r.codes())
            ok, diffs = replay_v8(ep['transcript'], factory(FIXTURE))
            self.assertTrue(ok, diffs)
            # the log holds the first package and every model request, none flagged, none with private text
            recs = self.read_log(root)
            self.assertEqual(recs[0]['what'], 'package')
            self.assertEqual(json.loads(recs[0]['text'])['package'], hx.PACKAGE_SCHEMA)
            reqs = [x for x in recs if x['what'] == 'model_request']
            self.assertEqual(len(reqs), len(PLAN) + 1)
            self.assertTrue(all('problems' not in x for x in reqs))
            self.assertEqual(hx.scan_package(json.dumps(recs), FIXTURE['fixture_id']), [])
            # the first model request carries the first package exactly as the builder made it
            self.assertIn(json.dumps(recs[0]['text'])[1:-1], reqs[0]['text'])
            # a record built only from what Pi handed the model ends equal to the world's final view
            for text in tool_results(events):
                if '"observation"' in text:
                    builder.observe_reply(text)
            world = w.WorldSessionV8(FIXTURE)
            for _, name, args in PLAN:
                world.call(name.split('__')[-1], args)
            self.assertTrue(builder.record.matches(world._runner.view()))

    def test_the_default_switches_send_the_v07_first_message(self):
        with tempfile.TemporaryDirectory() as root:
            builder, log, edge, events, record = self.run_episode(root, {})
            first = 'Initial observation: ' + json.dumps({'observation': w.WorldSessionV8(FIXTURE).initial_observation()})
            self.assertEqual(builder.first_prompt(), first)
            self.assertTrue(record['valid'])
            content = json.loads(edge.requests[0]['body'])['messages'][1]['content']
            text = content if isinstance(content, str) else ''.join(c.get('text', '') for c in content)
            self.assertEqual(text, first)                                # Pi passed our first message on untouched

    def test_a_request_that_would_leak_is_refused_before_any_model_and_the_run_is_invalid(self):
        with tempfile.TemporaryDirectory() as root:
            builder, log, edge, events, record = self.run_episode(root, {}, prompt='Note: the delayed_arrival_day is 5.')
            self.assertEqual(len(edge.requests), 0)                       # nothing reached the model
            self.assertFalse(record['valid'])
            self.assertIn("contains 'delayed_arrival_day'", record['invalid_reasons'])
            recs = self.read_log(root)
            self.assertTrue(recs and 'text' not in recs[-1] and recs[-1]['problems'])   # logged by hash only


if __name__ == '__main__':
    unittest.main()
