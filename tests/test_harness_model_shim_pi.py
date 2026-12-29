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
        support.fresh_ledger()
        plan = hm.Plan([{'id': model, 'provider': provider}])
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
            shim = hm.ModelShim(plan, {provider: edge}, keys={provider: 'real-key-held-by-python'}, min_interval=0,
                                sleep=lambda s: None, ledger_dir=ledger)
            srv = hm.ShimServer(shim)
            srv.__enter__()
            self.token = srv.token
            try:
                return self._pi(shim, edge, srv, root, model)
            finally:
                srv.__exit__(None, None, None)

    def _pi(self, shim, edge, srv, root, model):
        if True:
            with pr.PiRpcSession(base_url=srv.base_url, model_id=model, workdir=str(Path(root) / 'w'),
                                 mcp_command=sys.executable, mcp_args=[STUB], api_key=srv.token) as s:
                events = s.prompt('Begin.')
                self.assertNotIn(srv.token, json.dumps(s.run_record()))
                self.assertNotIn(srv.token, '\n'.join(s.stderr_lines))
                self.assertEqual((s.agent_dir / 'models.json').stat().st_mode & 0o777, 0o600)
                self.assertEqual(s.agent_dir.stat().st_mode & 0o777, 0o700)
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
                    self.assertNotIn(self.token, r['body'].decode() + json.dumps(r['headers']))                    # the run token goes nowhere upstream
                    self.assertEqual(r['headers']['Authorization'], 'Bearer real-key-held-by-python')
                    self.assertTrue(set(sent) <= {'model', 'messages', 'tools', 'tool_choice', 'temperature', 'max_tokens', 'parallel_tool_calls'})
                self.assertEqual(shim.accounting()[provider]['requests'], 2)
                if provider == 'sarvam':
                    self.assertGreater(shim.spend.spent_inr, 0)


if __name__ == '__main__':
    unittest.main()


@need_pi
class NoOtherNetworkCallThroughTheShim(unittest.TestCase):
    def test_pi_talks_only_to_the_shim_when_everything_else_is_a_canary(self):
        from test_harness_pi_runtime import Canary
        canary = Canary()
        try:
            edge = Edge(lambda req, n: reply(content='done', usage={'prompt_tokens': 5, 'completion_tokens': 1}))
            support.fresh_ledger()
            plan = hm.Plan([{'id': 'sarvam-105b', 'provider': 'sarvam'}])
            with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
                shim = hm.ModelShim(plan, {'sarvam': edge}, keys={'sarvam': 'k-held-by-python'}, min_interval=0,
                                    sleep=lambda s: None, ledger_dir=ledger)
                with hm.ShimServer(shim) as srv:
                    px = {'HTTP_PROXY': canary.url, 'HTTPS_PROXY': canary.url, 'ALL_PROXY': canary.url}
                    with pr.PiRpcSession(base_url=srv.base_url, model_id='sarvam-105b', workdir=str(Path(root) / 'w'),
                                         mcp_command=sys.executable, mcp_args=[STUB], extra_env=px, api_key=srv.token) as s:
                        s.prompt('Begin.')
            self.assertEqual(len(edge.requests), 1)         # the shim's mock edge is the only place a request went
            self.assertEqual(canary.hits, 0)                # nothing else tried to leave the machine
        finally:
            canary.close()
