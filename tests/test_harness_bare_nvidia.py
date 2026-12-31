"""Issue #135: the NVIDIA route (trial key, two exact model ids), off by default. Property tests for who may reach it, pinned tests for the retry of a
5xx, the key and the record. No real model call, no network, no key: the transport is a scripted fake and the key is a made-up string."""
import json
import tempfile
import unittest

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
import test_harness_model_shim as ms
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_gate as gate
from supplychainworld import harness_live_transport as lt
from supplychainworld import harness_model_shim as hm
from supplychainworld import llm_adapter as la
from supplychainworld import nvidia_adapter as nv

NEMO, QWEN = nv.NVIDIA_MODELS
FAKE_KEY = 'nvapi-NOT-A-REAL-KEY-0123456789'


def shim_for(edge, models=None, **kw):
    support.fresh_ledger()
    plan = hm.Plan(models or [{'id': NEMO, 'provider': 'nvidia'}], **{k: v for k, v in kw.items() if k in ('max_requests', 'max_retries')})
    tmp = tempfile.TemporaryDirectory()
    shim = hm.ModelShim(plan, {'nvidia': edge}, keys={'nvidia': FAKE_KEY}, min_interval=0, sleep=lambda s: None, ledger_dir=tmp.name)
    shim._tmp = tmp
    return shim


class WhoMayReachTheRoute(unittest.TestCase):
    def test_exactly_two_ids_and_a_fixed_host(self):
        self.assertEqual(nv.NVIDIA_MODELS, ('nvidia/nemotron-3-ultra-550b-a55b', 'qwen/qwen4-35b-a3b'))
        self.assertEqual(lt.LIVE_HOSTS['nvidia'], 'integrate.api.nvidia.com')
        self.assertEqual(nv.NvidiaConfig(NEMO).endpoint, nv.ENDPOINT)
        with self.assertRaises(nv.NvidiaModelNotAllowed):
            nv.NvidiaConfig(NEMO, endpoint='https://example.invalid/v1/chat/completions')

    @settings(max_examples=150, derandomize=True, suppress_health_check=list(HealthCheck), deadline=None)
    @given(st.one_of(st.text(max_size=60), st.sampled_from([NEMO + ' ', NEMO + ':free', NEMO.upper(), 'nvidia/nemotron-3-ultra', 'qwen/qwen4-35b-a3b-instruct',
                                                            'qwen/qwen4-235b', 'meta/llama-3.1-8b-instruct', 'z-ai/glm-5', '', None, 7])))
    def test_any_other_id_is_refused_by_the_config_and_by_the_plan(self, model):
        if model in nv.NVIDIA_MODELS:
            return
        with self.assertRaises(la.ModelNotAllowedError):
            nv.NvidiaConfig(model)
        with self.assertRaises(hm.PlanError):
            hm.Plan([{'id': model, 'provider': 'nvidia'}])

    def test_the_two_ids_run_on_the_nvidia_route_only(self):
        for m in nv.NVIDIA_MODELS:
            hm.Plan([{'id': m, 'provider': 'nvidia'}])
            for other in ('openrouter', 'sarvam'):
                with self.assertRaises(hm.PlanError):
                    hm.Plan([{'id': m, 'provider': other}])
        ids = {(m['id'], m['provider']) for m in bc.RUNNABLE_MODELS}
        self.assertTrue({(NEMO, 'nvidia'), (QWEN, 'nvidia')} <= ids)

    def test_it_is_off_by_default_no_committed_plan_names_it(self):
        for name in gate.PLAN_FILES:
            plan = json.loads((gate.CHECK / name).read_text()) if hasattr(gate, 'CHECK') else json.loads((gate.ROOT / 'evidence' / 'harness-bare-check' / name).read_text())
            self.assertNotIn('nvidia', {m['provider'] for m in plan['models']}, name)


class TheRequestAndTheRecord(unittest.TestCase):
    def test_the_key_goes_in_the_header_only_and_never_into_the_records(self):
        seen = []

        def edge(req):
            seen.append(req)
            return ms.reply(calls=ms.TOOL_CALL, usage={'prompt_tokens': 5, 'completion_tokens': 2})
        shim = shim_for(edge)
        status, body = ms.post(shim, NEMO)
        self.assertEqual(status, 200)
        self.assertEqual(len(seen), 1)
        blob = json.dumps(shim.request_log) + json.dumps(shim.accounting()) + json.dumps(body)
        self.assertNotIn(FAKE_KEY, blob)
        self.assertEqual(seen[0]['headers']['Authorization'], 'Bearer ' + FAKE_KEY)
        self.assertNotIn(FAKE_KEY, json.dumps(seen[0]['body'], default=str))
        self.assertEqual(shim.accounting()['nvidia']['route'], nv.ROUTE)

    def test_a_502_is_retried_and_counted_as_one_logical_call(self):
        calls = []

        def edge(req):
            calls.append(1)
            if len(calls) == 1:
                return 502, {}, b'{"error":"bad gateway"}'
            return ms.reply(calls=ms.TOOL_CALL, usage={'prompt_tokens': 5, 'completion_tokens': 2})
        shim = shim_for(edge, max_retries=2)
        status, _ = ms.post(shim, NEMO)
        self.assertEqual(status, 200)
        self.assertEqual(len(calls), 2)
        row = shim.request_log[-1]
        self.assertEqual(row['provider'], 'nvidia')
        self.assertEqual(row['retry_statuses'], [502])

    @settings(max_examples=25, derandomize=True, suppress_health_check=list(HealthCheck), deadline=None)
    @given(st.text(min_size=8, max_size=60), st.text(min_size=8, max_size=60))
    def test_no_prompt_or_reply_text_reaches_the_record(self, prompt, answer):
        shim = shim_for(lambda req: ms.reply(content=answer, usage={'prompt_tokens': 7, 'completion_tokens': 3}))
        ms.post(shim, NEMO, content=prompt)
        blob = json.dumps(shim.request_log) + json.dumps(shim.accounting())
        for text in (prompt, answer):
            if len(text.strip()) >= 8 and text.strip() not in ('provider', 'nvidia'):
                self.assertNotIn(json.dumps(text)[1:-1], blob)

    def test_a_reply_that_reports_a_cost_stops_the_route(self):
        shim = shim_for(lambda req: ms.reply(calls=ms.TOOL_CALL, usage={'prompt_tokens': 5, 'completion_tokens': 2, 'cost': 0.01}))
        ms.post(shim, NEMO)
        status, _ = ms.post(shim, NEMO)
        self.assertNotEqual(status, 200)
        self.assertTrue(shim.accounting()['nvidia']['stopped'])


class AnErrorBodyIsNotKeptForThisRoute(unittest.TestCase):
    def test_the_episode_stop_for_nvidia_holds_the_error_class_only(self):
        text = (__import__('pathlib').Path(__file__).resolve().parents[1] / 'scripts' / 'harness_bare_episode.py').read_text()
        self.assertIn("type(exc).__name__ if provider == 'nvidia' else str(exc)[:200]", text)


class TheKeyIsCheckedByNameOnly(unittest.TestCase):
    def test_the_key_name_is_listed_and_no_value_is_in_any_committed_nvidia_file(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(nv.CREDENTIAL_ENV, 'NVIDIA_API_KEY')
        for rel in ('src/supplychainworld/nvidia_adapter.py', 'src/supplychainworld/harness_live_transport.py', 'scripts/harness_bare_run.py'):
            text = (root / rel).read_text()
            self.assertNotRegex(text, r'nvapi-[A-Za-z0-9_\-]{20,}', rel)


if __name__ == '__main__':
    unittest.main()
