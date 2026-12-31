"""Issue #133: the plan for Gemma 4 and DeepSeek 1214 (two paid Sarvam models), the Sarvam price table version 2 beside the frozen one, and
the choice of plan. No model call, no network call, no key: the transport under test is a fake that returns a scripted reply."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from test_harness_bare_run import Base, Fake, make_run
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_gate as gate
from supplychainworld import harness_bare_run as run
from supplychainworld import harness_sarvam_total as sat
from supplychainworld import llm_adapter as la
from supplychainworld import sarvam_adapter as v1
from supplychainworld import sarvam_adapter_v2 as v2

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / 'evidence' / 'harness-bare-check'
PLAN = json.loads((CHECK / 'plan_gemma_deepseek_1.json').read_text())
FIRST = json.loads((CHECK / 'plan.json').read_text())
GEMMA, D1214, D1017 = 'gemma4', 'deepseekv4.1-flash-1214', 'deepseekv4.1-flash-1017'
NEW = (GEMMA, D1214)


class TheFrozenAdapterIsUntouched(unittest.TestCase):
    def test_the_frozen_table_still_has_exactly_its_three_models(self):
        self.assertEqual(sorted(v1.PRICES_INR_PER_M), ['deepseekv4.1-flash-1017', 'glm5.3-flash', 'sarvam-105b'])
        text = (ROOT / 'src' / 'supplychainworld' / 'sarvam_adapter.py').read_text()
        self.assertNotIn('gemma4', text)
        self.assertNotIn('1214', text)


class ThePriceTableVersion2(unittest.TestCase):
    def test_it_keeps_every_old_row_and_adds_exactly_two(self):
        for k, v in v1.PRICES_INR_PER_M.items():
            self.assertEqual(v2.PRICES_INR_PER_M[k], v, k)
        self.assertEqual(sorted(set(v2.PRICES_INR_PER_M) - set(v1.PRICES_INR_PER_M)), sorted(NEW))
        self.assertEqual(v2.PRICES_INR_PER_M[GEMMA], (35.0, 90.0))
        self.assertEqual(v2.PRICES_INR_PER_M[D1214], (14.0, 55.0))
        self.assertEqual(sorted(v2.NEW_IN_V2), sorted(NEW))

    @settings(max_examples=120, derandomize=True, suppress_health_check=list(HealthCheck), deadline=None)
    @given(st.one_of(st.text(max_size=40), st.sampled_from(sorted(v2.PRICES_INR_PER_M) + ['gemma4 ', 'Gemma4', 'gemma-4', 'google/gemma-4-31b-it:free',
                                                                                             'deepseekv4.1-flash-12141', 'deepseekv4.1-flash-1214-interactive',
                                                                                             'deepseekv4-pro', 'glm5.3'])))
    def test_a_model_is_admitted_only_by_its_exact_id(self, model):
        if model in v2.PRICES_INR_PER_M:
            self.assertEqual(v2.SarvamConfig(model).model, model)
        else:
            with self.assertRaises(la.ModelNotAllowedError):
                v2.SarvamConfig(model)

    @settings(max_examples=120, derandomize=True, suppress_health_check=list(HealthCheck), deadline=None)
    @given(st.sampled_from(sorted(v2.PRICES_INR_PER_M)), st.integers(0, 5_000_000), st.integers(0, 5_000_000))
    def test_the_price_is_the_pinned_rate_plus_gst(self, model, pt, ct):
        pin, pout = v2.PRICES_INR_PER_M[model]
        self.assertAlmostEqual(v2.price_inr(model, pt, ct), (pt * pin + ct * pout) / 1e6 * 1.18, places=9)

    def test_the_old_adapter_still_refuses_the_new_models_and_the_new_one_prices_them(self):
        for m in NEW:
            with self.assertRaises(la.ModelNotAllowedError):
                v1.SarvamConfig(m)
            self.assertEqual(v2.SarvamConfig(m).pricing['per_million_tokens_input_output'], list(v2.PRICES_INR_PER_M[m]))

    def test_the_hash_of_the_table_covers_the_new_rows(self):
        h = sat.price_table_hash()
        self.assertRegex(h, r'^[0-9a-f]{64}$')
        for m in NEW:
            bumped = dict(v2.PRICES_INR_PER_M, **{m: (v2.PRICES_INR_PER_M[m][0] + 1, v2.PRICES_INR_PER_M[m][1])})
            from unittest import mock
            with mock.patch.object(v2, 'PRICES_INR_PER_M', bumped):
                self.assertNotEqual(sat.price_table_hash(), h, m)


class TheTransportPricesAndGuards(unittest.TestCase):
    """The v2 transport reserves the worst case before anything is sent, settles on the reported usage, refuses a model outside the table
    without sending, and counts the worst case when billing is unknown: the same rules as the frozen transport."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = str(Path(self.tmp.name) / 'ledger.jsonl')
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, model, max_tokens=64):
        return {'body': json.dumps({'model': model, 'max_tokens': max_tokens, 'messages': [{'role': 'user', 'content': 'x'}]}).encode(), 'headers': {}}

    def transport(self, usage=None, status=200, raise_exc=None):
        def base(req):
            self.sent.append(req)
            if raise_exc:
                raise raise_exc
            body = {'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}]}
            if usage is not None:
                body['usage'] = usage
            return status, {}, json.dumps(body).encode()
        return v2.SarvamTransport(base, v2.SarvamSpend(1000.0, self.ledger))

    def test_gemma_is_priced_at_its_own_rate(self):
        t = self.transport(usage={'prompt_tokens': 1000, 'completion_tokens': 200})
        status, _, raw = t(self.request(GEMMA))
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertAlmostEqual(data['usage']['cost_inr'], (1000 * 35 + 200 * 90) / 1e6 * 1.18, places=9)
        self.assertAlmostEqual(t.spend.spent_inr, data['usage']['cost_inr'], places=9)

    def test_a_model_outside_the_table_is_refused_and_nothing_is_sent_or_reserved(self):
        t = self.transport(usage={'prompt_tokens': 1, 'completion_tokens': 1})
        for m in ('deepseekv4-pro', 'gemma4-x', '', 'google/gemma-4-31b-it:free'):
            status, _, _ = t(self.request(m))
            self.assertEqual(status, 403, m)
        self.assertEqual(self.sent, [])
        self.assertEqual(t.spend.spent_inr, 0.0)

    def test_a_missing_usage_or_a_failure_counts_the_worst_case(self):
        t = self.transport(usage=None)
        t(self.request(D1214, max_tokens=500))
        worst = v2.price_inr(D1214, len(self.request(D1214, 500)['body']) / v2.CHARS_PER_TOKEN_WORST, 500)
        self.assertAlmostEqual(t.spend.spent_inr, worst, places=9)
        t2 = self.transport(raise_exc=OSError('boom'))
        with self.assertRaises(OSError):
            t2(self.request(GEMMA, max_tokens=500))
        self.assertGreater(t2.spend.spent_inr, 0.0)                    # the reservation stays counted: the call may have been billed

    def test_a_call_that_could_pass_the_cap_is_not_sent(self):
        t = v2.SarvamTransport(lambda r: self.fail('sent'), v2.SarvamSpend(0.0001, self.ledger))
        status, _, _ = t(self.request(GEMMA, max_tokens=4000))
        self.assertEqual(status, 402)


class TheGemmaDeepseekPlanFile(unittest.TestCase):
    def test_it_is_exactly_the_two_models_by_exact_id_both_on_sarvam(self):
        self.assertEqual([m['id'] for m in PLAN['models']], [GEMMA, D1214])
        self.assertEqual({m['provider'] for m in PLAN['models']}, {'sarvam'})
        self.assertNotIn('latest', json.dumps(PLAN['models']))
        self.assertNotIn('1017', json.dumps(PLAN['models']))
        self.assertEqual(PLAN['queue_length'], 22)
        self.assertEqual(PLAN['queue'], bc.build_queue(bc.GEMMA_DEEPSEEK_MODELS))
        self.assertEqual([s['kind'] for s in PLAN['queue']].count('probe'), 2)
        self.assertEqual({s['provider'] for s in PLAN['queue']}, {'sarvam'})

    def test_the_cost_estimate_is_stated_per_model_and_is_a_few_tens_of_rupees(self):
        pm = PLAN['estimate']['per_model']
        self.assertEqual(sorted(pm), sorted(NEW))
        total = sum(v['inr_probe_est'] + v['inr_full_set_est'] for v in pm.values())
        self.assertAlmostEqual(PLAN['spend']['expected_sarvam_inr'], total, delta=0.2)
        self.assertTrue(40 < PLAN['spend']['expected_sarvam_inr'] < 200, PLAN['spend']['expected_sarvam_inr'])
        self.assertGreater(pm[GEMMA]['inr_full_set_est'], pm[D1214]['inr_full_set_est'])          # Gemma is the dearer model
        for c in PLAN['estimate']['cells']:
            self.assertIn('none: calls and tokens borrowed from', c['reference'])                  # an estimate, and labelled as one

    def test_nothing_is_compared_and_it_says_what_it_follows(self):
        self.assertEqual(PLAN['limits_of_two_repeats']['compared_models'], [])
        self.assertEqual(PLAN['addendum']['of_run'], '3ed5391d2b8b')
        self.assertIn('stays `incomplete`', PLAN['addendum']['why'])
        self.assertIn('8192', PLAN['addendum']['reasoning_note'])
        self.assertNotIn('addendum', FIRST)

    def test_it_binds_the_new_adapter_and_the_new_price_table(self):
        self.assertIn('src/supplychainworld/sarvam_adapter_v2.py', PLAN['bound']['rule_files_sha256'])
        self.assertIn('src/supplychainworld/sarvam_adapter.py', PLAN['bound']['rule_files_sha256'])
        self.assertEqual(PLAN['bound']['price_table_sha256'], sat.price_table_hash())
        self.assertTrue(gate.bound_ok(PLAN))

    def test_hash_doc_and_rebuild_agree(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts'))
        import harness_bare_plan as plan_script
        self.assertEqual(bc.plan_hash(PLAN), PLAN['plan_sha256'])
        doc = (ROOT / 'docs' / 'harness-bare-gemma-deepseek-1-plan.md').read_text()
        self.assertEqual(re.search(r'plan_sha256: `([0-9a-f]{64})`', doc).group(1), PLAN['plan_sha256'])
        self.assertEqual(PLAN, plan_script.build(ledger_total=PLAN['spend']['ledger_total_at_plan_inr'], gemma_deepseek=True))
        self.assertNotEqual(PLAN['plan_sha256'], FIRST['plan_sha256'])

    def test_the_plan_of_run_6cd8b7d63cf1_is_kept_unedited(self):
        old = json.loads((CHECK / 'plan_of_run_6cd8b7d63cf1.json').read_text())
        state = json.loads((CHECK / 'runs' / '6cd8b7d63cf1' / 'state.json').read_text())
        self.assertEqual(old['plan_sha256'], '39e1b99155ac9f39330bea5ef324c58791a42c136cfed21b791e8e04443df054')
        self.assertEqual(old['plan_sha256'], state['plan_sha256'])
        self.assertEqual(bc.plan_hash(old), old['plan_sha256'])


class ThePlanChoiceForThisPlan(unittest.TestCase):
    ENV = {gate.PLAN_ENV: 'plan_gemma_deepseek_1.json'}

    def test_it_is_a_listed_plan_with_its_own_document(self):
        self.assertEqual(gate.plan_path(self.ENV).name, 'plan_gemma_deepseek_1.json')
        self.assertEqual(gate.doc_path(self.ENV).name, 'harness-bare-gemma-deepseek-1-plan.md')
        with self.assertRaises(bc.BareCheckError):
            gate.plan_path({gate.PLAN_ENV: 'plan_gemma_deepseek_2.json'})

    def test_a_go_for_another_plan_does_not_open_it(self):
        with tempfile.TemporaryDirectory() as d:
            go = Path(d) / 'go.json'
            go.write_text(json.dumps({'message_id': 'm', 'plan_sha256': FIRST['plan_sha256']}))
            self.assertFalse(gate.go_valid(go, env=self.ENV))
            go.write_text(json.dumps({'message_id': 'm', 'plan_sha256': PLAN['plan_sha256']}))
            self.assertTrue(gate.go_valid(go, env=self.ENV))
            self.assertFalse(gate.go_valid(go, env={gate.PLAN_ENV: 'plan.json'}))

    def test_the_models_are_runnable_and_only_by_the_provider_of_the_plan(self):
        ids = {m['id'] for m in bc.RUNNABLE_MODELS}
        self.assertTrue(set(NEW) <= ids)
        from supplychainworld import harness_model_shim as hm
        for m in NEW:
            hm.Plan([{'id': m, 'provider': 'sarvam'}])
            with self.assertRaises(hm.PlanError):
                hm.Plan([{'id': m, 'provider': 'openrouter'}])               # not a free model: the OpenRouter adapter refuses it

    def test_the_keys_check_asks_only_for_the_sarvam_key(self):
        def keys_ok(env):
            state = gate.gather(dict(self.ENV, **env), listing_fn=lambda: [])
            self.assertEqual(state['plan']['providers'], ['sarvam'])
            return next(c['ok'] for c in bc.launch_checks(state) if c['name'] == 'keys present by name')
        self.assertTrue(keys_ok({'SARVAM_API_KEY': 'k'}))                    # no OpenRouter key is needed: no OpenRouter model is in the plan
        self.assertFalse(keys_ok({}))
        self.assertFalse(keys_ok({'OPENROUTER_API_KEY': 'k'}))


class TheDriverRunsBothModels(Base):
    def test_all_22_steps_run_nothing_is_compared_and_the_verdict_stays_incomplete(self):
        fake = Fake(self.repo)
        make_run(self.env, self.repo, fake, plan=PLAN).run()
        self.assertEqual(len(fake.calls), 22)
        self.assertEqual({c[0] for c in fake.calls}, set(NEW))
        state = json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, self.claim()['run_id'])))
        self.assertEqual(state['status'], 'finished')
        self.assertEqual(state['result']['verdict'], 'incomplete')
        self.assertEqual(state['result']['models'], list(NEW))

    def test_a_step_for_the_old_deepseek_is_refused_by_this_plan(self):
        step = dict(PLAN['queue'][0], model=D1017)
        class R(run.Run):
            def __init__(self):
                self.plan = PLAN
        with self.assertRaises(run.RunStopped) as cm:
            R()._step(step)
        self.assertEqual(cm.exception.reason, 'not_started')


if __name__ == '__main__':
    unittest.main()
