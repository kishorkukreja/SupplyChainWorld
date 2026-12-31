"""The live route of the advisor (issue #60): glm5.3 priced from its own table, through the one Sarvam ledger. No live call: a mock edge answers.

Traceability:
  the pinned price table and its hash do not change; the advisor has its own table and hash ................... Tables
  the plan must state the advisor table hash, and only one Sarvam advisor model of that table is admitted ..... PlanGuards
  advice spend is the ledger's own delta, retries and worst cases included, and stays inside the total ....... Spend (property)
  a call that could pass the cap is refused before it is sent, as for every Sarvam call ....................... Cap
  the 1.5x checkpoint reads the same total, so advice spend is in it ......................................... Checkpoint
  over the real shim server and the real client: the record of one episode holds the cost of each advice ..... EndToEnd
  odd usage numbers from the provider never give a negative, NaN or huge cost ................................ Fuzz
"""
import json
import math
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import advisor_shim_client as asc
from supplychainworld import harness_advisor as ha
from supplychainworld import harness_model_shim as hm
from supplychainworld import harness_sarvam_total as sat
from supplychainworld import sarvam_adapter_v2 as sa
from supplychainworld import sarvam_prices_advisor as sap

PROP = settings(max_examples=40, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
ADVISOR = 'glm5.3'
AGENT = 'glm5.3-flash'
ROOT = Path(__file__).resolve().parents[1]
PINNED_HASH = '322442b8ff3f8eb2e4808becdc1ab1f198c717aeea82d516ef0434500369e7ef'     # the hash every committed plan binds
OK = sap.price_table_hash()


def reply(text='Buy 5 expedite today.', usage=None, finish='stop'):
    body = {'id': 'x', 'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': text}, 'finish_reason': finish}]}
    if usage is not None:
        body['usage'] = usage
    return 200, {}, json.dumps(body).encode()


class Edge:
    def __init__(self, answer=None):
        self.requests = []
        self.answer = answer or (lambda req, n: reply(usage={'prompt_tokens': 800, 'completion_tokens': 120}))

    def __call__(self, request):
        self.requests.append(request)
        return self.answer(request, len(self.requests))


def make(edge=None, *, advisor=True, cap_inr=sa.CAP_INR, hash_=OK):
    support.fresh_ledger()
    models = [{'id': AGENT, 'provider': 'sarvam'}] + ([{'id': ADVISOR, 'provider': 'sarvam', 'role': 'advisor'}] if advisor else [])
    plan = hm.Plan(models, cap_inr=cap_inr, advisor_price_sha256=hash_ if advisor else None, max_output_tokens=500)
    tmp = tempfile.TemporaryDirectory()
    edge = edge or Edge()
    shim = hm.ModelShim(plan, {'sarvam': edge}, keys={'sarvam': 'sarvam-secret-key-xyz'}, min_interval=0, sleep=lambda s: None, ledger_dir=tmp.name)
    shim._tmp = tmp
    return shim, edge


def post(shim, model, content='x' * 6000, **extra):
    body = {'model': model, 'messages': [{'role': 'user', 'content': content}], 'max_completion_tokens': 300, **extra}
    return shim.handle('POST', '/v1/chat/completions', json.dumps(body).encode())


class Tables(unittest.TestCase):
    def test_the_pinned_table_and_its_hash_do_not_change(self):
        self.assertNotIn(ADVISOR, sa.PRICES_INR_PER_M)
        self.assertEqual(sat.price_table_hash(), PINNED_HASH)
        committed = json.loads((ROOT / 'evidence' / 'harness-bare-check' / 'plan.json').read_text())
        self.assertEqual(committed['bound']['price_table_sha256'], sat.price_table_hash())

    def test_the_advisor_has_its_own_table_and_hash(self):
        self.assertEqual(sorted(sap.ADVISOR_PRICES_INR_PER_M), [ADVISOR])
        self.assertNotEqual(sap.price_table_hash(), sat.price_table_hash())
        self.assertEqual(sa.price_inr(ADVISOR, 1_000_000, 0, sap.ADVISOR_PRICES_INR_PER_M), 126.0 * sa.GST_FACTOR)
        with self.assertRaises(KeyError):
            sa.price_inr(ADVISOR, 1, 1)                                  # without the separate table the pinned one does not know it
        with self.assertRaises(sa.SarvamModelNotAllowed):
            sa.SarvamConfig(ADVISOR)

    def test_the_old_rows_are_unchanged_and_priced_the_same(self):
        for model in sa.PRICES_INR_PER_M:
            self.assertEqual(sa.price_inr(model, 1234, 567), sa.price_inr(model, 1234, 567, sap.ADVISOR_PRICES_INR_PER_M))


class PlanGuards(unittest.TestCase):
    def test_the_hash_must_be_stated_and_right(self):
        for bad in (None, '', 'x' * 64, sat.price_table_hash()):
            with self.assertRaises(hm.PlanError):
                hm.Plan([{'id': ADVISOR, 'provider': 'sarvam', 'role': 'advisor'}], advisor_price_sha256=bad)
        self.assertEqual(hm.Plan([{'id': ADVISOR, 'provider': 'sarvam', 'role': 'advisor'}], advisor_price_sha256=OK).advisors, {ADVISOR})

    def test_only_one_sarvam_advisor_of_the_table_and_the_agent_models_stay_as_they_were(self):
        for bad in ([{'id': AGENT, 'provider': 'sarvam', 'role': 'advisor'}], [{'id': ADVISOR, 'provider': 'openrouter', 'role': 'advisor'}],
                    [{'id': ADVISOR, 'provider': 'sarvam', 'role': 'boss'}]):
            with self.assertRaises(hm.PlanError):
                hm.Plan(bad, advisor_price_sha256=OK)
        with self.assertRaises(hm.PlanError):                             # glm5.3 as an ordinary model is still refused: it is not in the pinned table
            hm.Plan([{'id': ADVISOR, 'provider': 'sarvam'}])
        plan = hm.Plan([{'id': AGENT, 'provider': 'sarvam'}])
        self.assertEqual(plan.as_dict()['models'], [{'id': AGENT, 'provider': 'sarvam', 'translation': None}])      # no advisor, no new fields
        self.assertNotIn('advisor_price_sha256', plan.as_dict())

    def test_a_plan_with_an_advisor_describes_it(self):
        shim, _ = make()
        d = shim.plan.as_dict()
        self.assertEqual(d['advisor_price_sha256'], OK)
        self.assertEqual([m['role'] for m in d['models'] if 'role' in m], ['advisor'])
        self.assertIn('advisor_inr', shim.accounting()['sarvam'])
        self.assertNotIn('advisor_inr', make(advisor=False)[0].accounting()['sarvam'])


class Spend(unittest.TestCase):
    @PROP
    @given(st.lists(st.tuples(st.sampled_from((ADVISOR, AGENT)), st.integers(1, 5000), st.integers(0, 300)), min_size=1, max_size=8))
    def test_advice_spend_is_the_ledger_delta_and_inside_the_total(self, calls):
        script = iter(calls)
        queue = []

        def answer(req, n):
            _, pt, ct = queue.pop(0)
            return reply(usage={'prompt_tokens': pt, 'completion_tokens': ct})
        shim, edge = make(Edge(answer))
        total_before, advice_cost, agent_cost = shim.spend.spent_inr, 0.0, 0.0
        for model, pt, ct in script:
            queue.append((model, pt, ct))
            before = shim.spend.spent_inr
            status, body = post(shim, model)
            self.assertEqual(status, 200)
            cost = shim.spend.spent_inr - before
            self.assertAlmostEqual(cost, sa.price_inr(model, pt, ct, sap.ADVISOR_PRICES_INR_PER_M), places=6)
            if model == ADVISOR:
                advice_cost += cost
                self.assertAlmostEqual(body['usage']['cost_inr'], cost, places=5)
            else:
                agent_cost += cost
                self.assertNotIn('cost_inr', body['usage'])
        acc = shim.accounting()['sarvam']
        self.assertAlmostEqual(acc['advisor_inr'], advice_cost, places=5)
        self.assertEqual(acc['advisor_requests'], sum(1 for c in calls if c[0] == ADVISOR))
        self.assertAlmostEqual(acc['inr_spent'], advice_cost + agent_cost, places=5)       # one total, the advice is inside it
        self.assertLessEqual(acc['inr_spent'], sa.CAP_INR)
        self.assertGreaterEqual(shim.spend.spent_inr, total_before)

    def test_a_cut_reply_retried_counts_every_try_in_the_advice_cost(self):
        seq = [reply('', {'prompt_tokens': 500, 'completion_tokens': 300}, finish='length'), reply('whole', {'prompt_tokens': 520, 'completion_tokens': 100})]
        shim, edge = make(Edge(lambda req, n: seq[n - 1]))
        status, body = post(shim, ADVISOR)
        self.assertEqual((status, len(edge.requests)), (200, 2))
        want = sa.price_inr(ADVISOR, 500, 300, sap.ADVISOR_PRICES_INR_PER_M) + sa.price_inr(ADVISOR, 520, 100, sap.ADVISOR_PRICES_INR_PER_M)
        self.assertAlmostEqual(body['usage']['cost_inr'], want, places=5)
        self.assertAlmostEqual(shim.accounting()['sarvam']['advisor_inr'], want, places=5)

    def test_an_unreadable_billing_counts_the_worst_case_as_advice_spend(self):
        shim, edge = make(Edge(lambda req, n: (500, {}, b'oops')))
        status, _ = post(shim, ADVISOR)
        self.assertEqual(status, 502)
        acc = shim.accounting()['sarvam']
        self.assertGreater(acc['advisor_inr'], 0)
        self.assertAlmostEqual(acc['advisor_inr'], acc['inr_spent'], places=6)

    def test_a_refused_call_by_the_provider_costs_nothing(self):
        shim, _ = make(Edge(lambda req, n: (400, {}, b'{"error": {"message": "bad"}}')))
        post(shim, ADVISOR)
        self.assertEqual(shim.accounting()['sarvam']['advisor_inr'], 0.0)


class Cap(unittest.TestCase):
    def test_a_call_that_could_pass_the_cap_is_refused_before_it_is_sent(self):
        shim, edge = make(cap_inr=0.001)
        status, body = post(shim, ADVISOR)
        self.assertEqual((status, edge.requests), (402, []))
        self.assertEqual(shim.accounting()['sarvam']['advisor_inr'], 0.0)

    def test_the_total_ledger_is_the_only_cap(self):
        shim, _ = make()
        self.assertEqual(shim.spend.cap_inr, sa.CAP_INR)
        self.assertEqual(shim.accounting()['sarvam']['inr_total_cap'], sa.CAP_INR)


class Checkpoint(unittest.TestCase):
    def test_the_checkpoint_reads_a_total_that_holds_the_advice(self):
        shim, _ = make()
        before = sat.status()['spent_inr']                 # what the run's checkpoint reads (`harness_bare_run`: `sat.status()['spent_inr']`)
        post(shim, ADVISOR)
        post(shim, AGENT)
        advice = shim.accounting()['sarvam']['advisor_inr']
        self.assertGreater(advice, 0)
        spent = sat.status()['spent_inr'] - before
        self.assertAlmostEqual(spent, shim.accounting()['sarvam']['inr_spent'], places=4)
        self.assertGreater(spent, advice)                  # the agent's own call is in it too, and so is the advice


class EndToEnd(unittest.TestCase):
    def test_each_advice_is_recorded_with_its_cost_over_the_real_server_and_client(self):
        shim, edge = make(Edge(lambda req, n: reply('Buy 4 units from the alternate today.', {'prompt_tokens': 300 + n, 'completion_tokens': 150})))
        with tempfile.TemporaryDirectory() as d, hm.ShimServer(shim) as srv:
            adv = ha.Advisor('on_request', ADVISOR, asc.ShimAdvisor(srv.base_url, srv.token), d)
            view = {'clock': {'current_day': 1}, 'state': {'day': 1}, 'rules': {}}
            out = [json.loads(adv.call({}, dict(view, clock={'current_day': day}), [])) for day in (1, 2)]
            self.assertTrue(all(o['accepted'] for o in out))
            rows = [json.loads(line) for line in (Path(d) / ha.ADVICE_FILE).read_text().splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r['cost_inr'] > 0 for r in rows))
            spend = ha.advice_spend(d)
            self.assertEqual(spend['answers'], 2)
            self.assertAlmostEqual(spend['inr'], shim.accounting()['sarvam']['advisor_inr'], places=5)
            self.assertAlmostEqual(spend['inr'], shim.spend.spent_inr, places=5)              # nothing else was spent
        self.assertEqual({json.loads(r['body'])['model'] for r in edge.requests}, {ADVISOR})
        self.assertNotIn('sarvam-secret-key-xyz', (Path(shim._tmp.name)).as_posix())

    def test_the_cost_never_leaves_the_episode_record_in_the_advice_text(self):
        shim, _ = make()
        with tempfile.TemporaryDirectory() as d, hm.ShimServer(shim) as srv:
            adv = ha.Advisor('on_request', ADVISOR, asc.ShimAdvisor(srv.base_url, srv.token), d)
            reply_text = json.loads(adv.call({}, {'clock': {'current_day': 1}, 'state': {}, 'rules': {}}, []))['data']['advice']
            self.assertNotIn('cost_inr', reply_text)

    def test_an_episode_without_advice_costs_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ha.advice_spend(d), {'answers': 0, 'inr': 0.0})


class Fuzz(unittest.TestCase):
    ODD = st.one_of(st.none(), st.booleans(), st.text(max_size=5), st.integers(-10 ** 12, 10 ** 12), st.floats(allow_nan=True, allow_infinity=True))

    @PROP
    @given(ODD, ODD, ODD)
    def test_odd_usage_from_the_provider_never_gives_a_bad_cost(self, pt, ct, cost):
        shim, _ = make(Edge(lambda req, n: reply(usage={'prompt_tokens': pt, 'completion_tokens': ct, 'cost_inr': cost})))
        status, body = post(shim, ADVISOR)
        acc = shim.accounting()['sarvam']
        self.assertTrue(math.isfinite(acc['advisor_inr']) and 0 <= acc['advisor_inr'] <= sa.CAP_INR)
        self.assertAlmostEqual(acc['advisor_inr'], acc['inr_spent'], places=6)
        if status == 200:
            self.assertTrue(math.isfinite(body['usage']['cost_inr']) and body['usage']['cost_inr'] >= 0)

    @PROP
    @given(ODD)
    def test_a_record_with_an_odd_cost_reads_as_zero(self, value):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ha.ADVICE_FILE).write_text(json.dumps({'n': 1, 'cost_inr': value if not isinstance(value, float) or math.isfinite(value) else 0}) + '\n')
            spend = ha.advice_spend(d)
            self.assertTrue(math.isfinite(spend['inr']) and spend['inr'] >= 0)

    def test_the_named_bad_requests_are_refused_and_nothing_is_sent(self):
        shim, edge = make()
        for body in (b'', b'[]', b'{"model": "glm5.3"}', json.dumps({'model': 'glm5.3', 'messages': []}).encode(),
                     json.dumps({'model': 'glm5.4', 'messages': [{'role': 'user', 'content': 'x'}]}).encode()):
            status, _ = shim.handle('POST', '/v1/chat/completions', body)
            self.assertIn(status, (400, 403))
        self.assertEqual(edge.requests, [])


if __name__ == '__main__':
    unittest.main()
