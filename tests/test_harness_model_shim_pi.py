"""Issue #102: stock Pi talks only to the shim; the shim talks only to a mock edge. No real model, key or network."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
from supplychainworld import harness_model_shim as hm
from supplychainworld import harness_pi_runner as pr
from test_harness_model_shim import TOOL_CALL, Edge, reply
from test_harness_pi_runtime import STUB, SIX, need_pi

MODELS = ['sarvam-105b', 'vendor/model-a:free']


@need_pi
class PiThroughTheShim(unittest.TestCase):
    def run_pi(self, model, provider):
        steps = [reply(calls=[dict(TOOL_CALL[0], function={'name': SIX[0], 'arguments': '{}'})],
                       usage={'prompt_tokens': 20, 'completion_tokens': 3}),
                 reply(content='done', usage={'prompt_tokens': 30, 'completion_tokens': 2})]
        edge = Edge(lambda req, n: steps[min(n, 2) - 1])
        plan = hm.Plan([{'id': model, 'provider': provider}])
        shim = hm.ModelShim(plan, {provider: edge}, keys={provider: 'real-key-held-by-python'}, min_interval=0,
                            sleep=lambda s: None)
        with tempfile.TemporaryDirectory() as root, hm.ShimServer(shim) as srv:
            with pr.PiRpcSession(base_url=srv.base_url, model_id=model, workdir=str(Path(root) / 'w'),
                                 mcp_command=sys.executable, mcp_args=[STUB]) as s:
                events = s.prompt('Begin.')
        return shim, edge, events

    def test_both_providers_through_real_pi(self):
        for model, provider in (('sarvam-105b', 'sarvam'), ('vendor/model-a:free', 'openrouter')):
            with self.subTest(model=model):
                shim, edge, events = self.run_pi(model, provider)
                self.assertEqual(events[-1]['type'], 'agent_settled')
                self.assertEqual(len(edge.requests), 2)
                for r in edge.requests:
                    sent = json.loads(r['body'])
                    self.assertEqual(sent['model'], model)
                    self.assertEqual([t['function']['name'] for t in sent['tools']], SIX)
                    self.assertNotIn(pr.DUMMY_KEY, r['body'].decode() + json.dumps(r['headers']))               # Pi's dummy key goes nowhere
                    self.assertEqual(r['headers']['Authorization'], 'Bearer real-key-held-by-python')
                    self.assertTrue(set(sent) <= {'model', 'messages', 'tools', 'tool_choice', 'temperature', 'max_tokens', 'parallel_tool_calls'})
                self.assertEqual(shim.accounting()[provider]['requests'], 2)
                if provider == 'sarvam':
                    self.assertGreater(shim.spend.spent_inr, 0)


if __name__ == '__main__':
    unittest.main()
