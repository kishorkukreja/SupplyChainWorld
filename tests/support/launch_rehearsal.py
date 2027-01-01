"""Rehearsal of the whole Pi bare launch (issue #125 follow-up). No model call, no real key, no network, nothing leaves this machine.

It clones this repository into a scratch directory whose `origin` is a scratch bare repository, puts a clearly fake go file and price
confirmation there (the real repository never gets them), serves two loopback stand-in providers, and then runs the REAL launch script
and driver in the scratch clone: the real launch gate, the real committed-ledger code, real Pi, the real model shim, the real world and
independent checker, and a push of state, rows and ledger to the scratch remote after every step. Only the models are scripted.

    PYTHONPATH=src python tests/support/launch_rehearsal.py --scratch /tmp/rehearsal --scenario clean
    PYTHONPATH=src python tests/support/launch_rehearsal.py --scratch /tmp/rehearsal --scenario stress

`clean`   all 66 steps, every model answers: expects finished, 66 steps, claim finished, result written, ledger on the remote.
`stress`  the first Sarvam model costs far more than its estimate (checkpoint pause, then the owner's ack), one free model answers 404 like
          the stopped run's ernie (probe fails, model set aside), and the run is killed twice (SIGTERM, then it is resumed with --takeover).
What it cannot show: a real provider, TLS, a real GitHub remote, the real prices, a container that disappears without a signal.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / 'src'))

import bare_dry_run as dry  # noqa: E402
from provider_standin import ProviderStandin  # noqa: E402
from supplychainworld import world_mcp_v7 as w  # noqa: E402

FIXTURES = ('s07-sudden-5d', 's07-warned-delayed-10d', 's07-warned-no-delay-10d', 's07-multitier-cancel-10d', 's07-alt-cheaper-10d')
FAKE_GO_ID = 'REHEARSAL-FAKE-NOT-AN-OWNER-GO'


def sh(*args, cwd=None, check=True):
    r = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError('%s failed: %s' % (' '.join(args[:3]), r.stderr[-400:]))
    return r.stdout


class Edge:
    """Stateless scripted model: finds the fixture from the scenario id in the request, the step from the number of tool calls so far."""

    def __init__(self, mult_for=None, fail_models=()):
        self.mult_for = mult_for or (lambda model: 1)
        self.fail_models = set(fail_models)
        self.by_scenario = {}
        for f in FIXTURES:
            fx = w.fixture_by_id(f)
            sid = re.findall(r'scn-[0-9a-f]{8}', json.dumps(fx))[0]
            self.by_scenario[sid] = dry.scripted_calls(fx)
        self.requests = 0

    def __call__(self, request):
        self.requests += 1
        body = json.loads(request['body'])
        model = body.get('model', '')
        if any(m in model for m in self.fail_models):
            return 404, {'Content-Type': 'application/json'}, json.dumps({'error': {'message': 'HTTP 404: This model is unavailable for free', 'code': 404}}).encode()
        m = re.search(r'scn-[0-9a-f]{8}', request['body'].decode('utf-8', 'replace'))
        calls = self.by_scenario.get(m.group(0), []) if m else []
        n = sum(1 for x in body.get('messages', []) if x.get('role') == 'assistant' and x.get('tool_calls'))
        mult = self.mult_for(model)
        usage = {'prompt_tokens': max(1, int(len(request['body']) // 4 * mult)), 'completion_tokens': max(1, int(50 * mult))}
        if n < len(calls):
            cid, name, args = calls[n]
            return dry.reply(calls=[{'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}], usage=usage)
        return dry.reply(content='done', usage=usage)


def scratch_clone(base, plan_file='plan.json', make_plan=None):
    base = Path(base)
    if base.exists():
        sh('rm', '-rf', str(base))
    base.mkdir(parents=True)
    origin, work = base / 'origin.git', base / 'work'
    sh('git', 'init', '--bare', '-q', '-b', 'main', str(origin))
    sh('git', 'clone', '-q', str(ROOT), str(work))
    sh('git', 'checkout', '-q', '-B', 'main', cwd=work)
    sh('git', 'remote', 'set-url', 'origin', str(origin), cwd=work)
    sh('git', 'config', 'user.email', 'rehearsal@example.invalid', cwd=work)
    sh('git', 'config', 'user.name', 'rehearsal', cwd=work)
    sh('git', 'push', '-q', 'origin', 'main', cwd=work)
    sh('git', 'fetch', '-q', 'origin', cwd=work)
    sh('git', 'branch', '-q', '-u', 'origin/main', cwd=work)
    (work / 'harness' / 'pi' / 'node_modules').symlink_to(ROOT / 'harness' / 'pi' / 'node_modules')
    if make_plan is not None:                       # a plan built in the scratch clone and committed to the scratch remote only (the real repository is untouched)
        make_plan(work)
        sh('git', 'add', '-A', 'evidence/harness-bare-check', 'docs', cwd=work)
        if subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=work).returncode:      # nothing to commit when the plan is already committed in the copy
            sh('git', 'commit', '-q', '-m', 'rehearsal plan', cwd=work)
        sh('git', 'push', '-q', 'origin', 'main', cwd=work)
    plan = json.loads((work / 'evidence' / 'harness-bare-check' / plan_file).read_text())
    table = sh(sys.executable, '-c', 'import sys; sys.path.insert(0, "src"); from supplychainworld import harness_sarvam_total as s; print(s.price_table_hash())', cwd=work).strip()
    now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    check = work / 'evidence' / 'harness-bare-check'
    (check / 'price_table_confirmation.json').write_text(json.dumps({'table_sha256': table, 'confirmed_utc': now, 'confirmed_by': 'REHEARSAL FAKE, scratch clone only', 'introductory_prices_read_utc': now, 'introductory_prices_read_by': 'REHEARSAL FAKE', 'introductory_prices_status': 'no_2027_price_published_double_assumed'}))
    (check / 'owner_go.json').write_text(json.dumps({'plan_sha256': plan['plan_sha256'], 'message_id': FAKE_GO_ID, 'given_by': 'REHEARSAL FAKE, scratch clone only'}))
    return origin, work, plan


def git_show(origin, path):
    r = subprocess.run(['git', '-C', str(origin), 'show', 'main:' + path], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def launch(work, urls, args=(), log=None, env_extra=None, script='scripts/harness_bare_run.py'):
    env = dict(os.environ, PYTHONPATH=str(work / 'src'), NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost', SCW_OPENROUTER_VIA_PROXY='1',
               SARVAM_API_KEY='rehearsal-fake-key', SCW_REQUIRE_PI='1', SCW_ALLOW_STANDIN_TEST='1')
    env.pop('OPENROUTER_API_KEY', None)
    env.update(env_extra or {})
    return subprocess.Popen([sys.executable, script, '--standin-urls', json.dumps(urls), *args], cwd=work, env=env,
                            stdout=open(log, 'ab'), stderr=subprocess.STDOUT)


def facts(origin, run_id):
    claim = json.loads(git_show(origin, 'config/sarvam_run_claim.json') or 'null')
    base = 'evidence/harness-bare-check/runs/%s/' % run_id
    state = json.loads(git_show(origin, base + 'state.json') or 'null')
    rows = [json.loads(x) for x in (git_show(origin, base + 'rows.jsonl') or '').splitlines() if x.strip()]
    result = json.loads(git_show(origin, base + 'result.json') or 'null')
    ledger = [json.loads(x) for x in (git_show(origin, 'config/sarvam_total_ledger.jsonl') or '').splitlines() if x.strip()]
    return claim, state, rows, result, ledger


def run_id_from(origin):
    claim = json.loads(git_show(origin, 'config/sarvam_run_claim.json') or 'null')
    return claim and claim.get('run_id')


def wait(proc, seconds):
    try:
        return proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None


def report(name, ok, detail=''):
    print('%s  %s %s' % ('PASS' if ok else 'FAIL', name, detail))
    return ok


def common_checks(origin, work, rid, expect_steps):
    expect_steps = int(expect_steps)
    claim, state, rows, result, ledger = facts(origin, rid)
    ok = True
    ok &= report('the fake go and price confirmation never reached the remote',
                 not git_show(origin, 'evidence/harness-bare-check/owner_go.json') and not git_show(origin, 'evidence/harness-bare-check/price_table_confirmation.json'))
    ok &= report('rows on the remote', len(rows) == expect_steps, '%d rows (expected %d)' % (len(rows), expect_steps))
    ok &= report('no row carries a leak or a non-positive quantity', all(not (r.get('row') or {}).get('leaks') and not (r.get('row') or {}).get('zero_quantity_accepted') for r in rows))
    ok &= report('the remote ledger equals the local ledger', (git_show(origin, 'config/sarvam_total_ledger.jsonl') or '') == (work / 'config' / 'sarvam_total_ledger.jsonl').read_text())
    spent = sum(r.get('inr', 0) for r in ledger if isinstance(r, dict) and r.get('inr'))
    return ok, claim, state, rows, result, ledger


def scenario_clean(base):
    origin, work, plan = scratch_clone(base)
    log = Path(base) / 'clean.log'
    edge = Edge()
    with ProviderStandin(edge) as sv, ProviderStandin(edge) as orr:
        urls = {'sarvam': sv.url, 'openrouter': orr.url}
        t0 = time.time()
        p = launch(work, urls, log=log)
        code = wait(p, 3 * 3600)
        print('exit code', code, 'seconds', round(time.time() - t0), 'model requests', edge.requests)
    rid = run_id_from(origin)
    ok, claim, state, rows, result, ledger = common_checks(origin, work, rid, 66)
    ok &= report('the launch script exited 0 and printed FINISHED', code == 0 and b'FINISHED' in log.read_bytes())
    ok &= report('claim finished', (claim or {}).get('status') == 'finished', str((claim or {}).get('status')))
    ok &= report('result written with a verdict', bool(result) and result.get('verdict') in ('consistent', 'flagged', 'incomplete'), str((result or {}).get('verdict')))
    ok &= report('every model passed its probe', not (state or {}).get('excluded'), str((state or {}).get('excluded')))
    print('result', json.dumps({k: (result or {}).get(k) for k in ('verdict', 'reasons', 'compared_models', 'not_compared', 'cells')})[:900])
    return ok


def scenario_followup(base):
    """The follow-up plan (issue #131) through the real launch script, gate, driver and Pi, with stand-in models. The gate reads the PUBLIC OpenRouter
    model list (one GET, no key), so this scenario needs the network for that and nothing else; it refuses if either model is not listed as free."""
    origin, work, plan = scratch_clone(base, 'plan_followup_1.json')
    log = Path(base) / 'followup.log'
    edge = Edge()
    with ProviderStandin(edge) as sv, ProviderStandin(edge) as orr:
        urls = {'sarvam': sv.url, 'openrouter': orr.url}
        t0 = time.time()
        p = launch(work, urls, log=log, env_extra={'SCW_BARE_PLAN': 'plan_followup_1.json'})
        code = wait(p, 3600)
        print('exit code', code, 'seconds', round(time.time() - t0), 'model requests', edge.requests)
    rid = run_id_from(origin)
    ok, claim, state, rows, result, ledger = common_checks(origin, work, rid, 22)
    ok &= report('the launch script exited 0 and printed FINISHED', code == 0 and b'FINISHED' in log.read_bytes())
    ok &= report('only the two follow-up models ran', {r['model'] for r in rows} == {m['id'] for m in plan['models']}, str(sorted({r['model'] for r in rows})))
    ok &= report('no Sarvam spend: the ledger is unchanged', (git_show(origin, 'config/sarvam_total_ledger.jsonl') or '') == (ROOT / 'config' / 'sarvam_total_ledger.jsonl').read_text())
    ok &= report('the verdict is incomplete and nothing is compared', (result or {}).get('verdict') == 'incomplete' and not (result or {}).get('compared_models'), str((result or {}).get('verdict')))
    ok &= report('claim finished', (claim or {}).get('status') == 'finished', str((claim or {}).get('status')))
    print('result', json.dumps({k: (result or {}).get(k) for k in ('verdict', 'reasons', 'compared_models', 'not_compared')})[:900])
    return ok


def scenario_gemma_deepseek(base):
    """The Gemma 4 / DeepSeek 1214 plan (issue #133): two PAID Sarvam models through the real launch script, gate, driver, Pi and the committed-ledger
    machinery, with a loopback stand-in in place of Sarvam and a fake go in the scratch clone. The scratch remote's ledger takes the stand-in spend; the
    real project ledger is never written. The stand-in prices come from the v2 table, so a model missing from it would be refused before any request."""
    origin, work, plan = scratch_clone(base, 'plan_gemma_deepseek_1.json')
    log = Path(base) / 'gemma_deepseek.log'
    edge = Edge()
    with ProviderStandin(edge) as sv, ProviderStandin(edge) as orr:
        urls = {'sarvam': sv.url, 'openrouter': orr.url}
        t0 = time.time()
        p = launch(work, urls, log=log, env_extra={'SCW_BARE_PLAN': 'plan_gemma_deepseek_1.json'})
        code = wait(p, 3600)
        print('exit code', code, 'seconds', round(time.time() - t0), 'model requests', edge.requests)
    rid = run_id_from(origin)
    ok, claim, state, rows, result, ledger = common_checks(origin, work, rid, 22)
    ok &= report('the launch script exited 0 and printed FINISHED', code == 0 and b'FINISHED' in log.read_bytes())
    ok &= report('only the two models of the plan ran', {r['model'] for r in rows} == {'gemma4', 'deepseekv4.1-flash-1214'}, str(sorted({r['model'] for r in rows})))
    base_ledger = (ROOT / 'config' / 'sarvam_total_ledger.jsonl').read_text()
    remote_ledger = git_show(origin, 'config/sarvam_total_ledger.jsonl') or ''
    ok &= report('the scratch remote ledger grew by the stand-in spend and starts from the real one', remote_ledger.startswith(base_ledger) and len(remote_ledger) > len(base_ledger))
    spent = {}
    for line in remote_ledger[len(base_ledger):].splitlines():
        rec = json.loads(line)
        if rec.get('kind') == 'settle':
            spent[rec.get('model')] = spent.get(rec.get('model'), 0.0) + float(rec.get('cost_inr') or 0)
    ok &= report('both models were billed and no other model', set(spent) <= {'gemma4', 'deepseekv4.1-flash-1214'} and len(spent) == 2, str(sorted(spent)))
    ok &= report('the verdict is incomplete and nothing is compared', (result or {}).get('verdict') == 'incomplete' and not (result or {}).get('compared_models'), str((result or {}).get('verdict')))
    ok &= report('claim finished', (claim or {}).get('status') == 'finished', str((claim or {}).get('status')))
    print('result', json.dumps({k: (result or {}).get(k) for k in ('verdict', 'reasons', 'compared_models', 'not_compared')})[:900])
    return ok


def scenario_stress(base):
    origin, work, plan = scratch_clone(base)
    log = Path(base) / 'stress.log'
    first_sarvam = next(m['id'] for m in plan['models'] if m['provider'] == 'sarvam')
    intellect = 'prime-intellect/intellect-4'
    # the first Sarvam model costs about 2.2 x what it did in the clean run: over 1.5 x its estimate, the INR 10 episode limit that existed when this was written is gone
    edge = Edge(mult_for=lambda model: 2.2 if first_sarvam in model else 1, fail_models=[intellect])
    ok = True
    with ProviderStandin(edge) as sv, ProviderStandin(edge) as orr:
        urls = {'sarvam': sv.url, 'openrouter': orr.url}
        p = launch(work, urls, log=log)
        code = wait(p, 3 * 3600)
        rid = run_id_from(origin)
        claim, state, rows, result, ledger = facts(origin, rid)
        text = log.read_bytes().decode('utf-8', 'replace')
        ok &= report('the first Sarvam model paused the run at the checkpoint', code == 2 and 'STOPPED: checkpoint' in text and (claim or {}).get('status') == 'paused_checkpoint',
                     'exit %s claim %s' % (code, (claim or {}).get('status')))
        ok &= report('a resume WITHOUT the ack is refused', wait(launch(work, urls, ['--resume', rid], log=log), 600) == 2)
        # the owner's ack, then kill the run twice after it has gone on a while
        for kill_after_rows in (len(rows) + 6, len(rows) + 14):
            p = launch(work, urls, ['--resume', rid, '--ack-checkpoint', '--takeover'], log=log)
            deadline = time.time() + 3600
            while time.time() < deadline and p.poll() is None:
                _, _, r2, _, _ = facts(origin, rid)
                if len(r2) >= kill_after_rows:
                    p.send_signal(signal.SIGTERM)
                    break
                time.sleep(5)
            c = wait(p, 600)
            print('killed after', kill_after_rows, 'rows, exit', c)
        p = launch(work, urls, ['--resume', rid, '--takeover'], log=log)
        code = wait(p, 3 * 3600)
    ok_c, claim, state, rows, result, ledger = common_checks(origin, work, rid, 57)     # 66 steps, minus the 404 model's 10 episodes, plus its one translated retry probe
    ok &= ok_c
    steps = [(r.get('model'), r.get('kind'), r.get('fixture_id'), r.get('repeat'), r.get('translation')) for r in rows]
    ok &= report('every step has exactly one row after two kills and resumes', len(steps) == len(set(steps)), '%d rows, %d distinct' % (len(steps), len(set(steps))))
    ok &= report('the final resume finished', code == 0, 'exit %s' % code)
    ok &= report('the 404 model was set aside and nobody took its place', intellect in json.dumps((state or {}).get('excluded')) and not any(m for m in (r.get('model') for r in rows if r.get('kind') == 'episode') if intellect in (m or '')),
                 str((state or {}).get('excluded')))
    ok &= report('result written', bool(result), str((result or {}).get('verdict')))
    print('claim', json.dumps(claim)[:300])
    return ok


class V9Edge:
    """Stateless scripted model for the v0.9 world: finds the scenario from its id in the request and advances the day once per call until the horizon, then says done.
    Both profiles get the same behaviour, so the pooled difference is exactly zero: this rehearses the plumbing, never a result."""

    def __init__(self):
        from supplychainworld import world_mcp_v9 as w9
        self.horizon = {}
        for f in w9.load_fixtures_v9():
            self.horizon[re.findall(r'scn-[0-9a-f]{8}', json.dumps(f))[0]] = f['horizon_days']
        self.requests = 0

    def __call__(self, request):
        self.requests += 1
        body = json.loads(request['body'])
        text = request['body'].decode('utf-8', 'replace')
        m = re.search(r'scn-[0-9a-f]{8}', text)
        horizon = self.horizon.get(m.group(0), 5) if m else 5
        msgs = body.get('messages', [])
        n = sum(1 for x in msgs if x.get('role') == 'assistant' and x.get('tool_calls'))
        last = msgs[-1] if msgs else {}
        c = last.get('content') or ''
        t = c if isinstance(c, str) else ''.join(x.get('text', '') for x in c)
        usage = {'prompt_tokens': max(1, len(request['body']) // 4), 'completion_tokens': 50}
        if t.startswith('Before the first action'):
            return dry.reply(content='Watch the supplier and protect the key order.', usage=usage)
        want = last.get('role') == 'tool' or t.startswith('Decision') or t.startswith('The plant is open')
        if want and n < horizon:
            return dry.reply(calls=[{'id': 'a%d' % (n + 1), 'type': 'function', 'function': {'name': 'mcp__world__advance_day', 'arguments': '{}'}}], usage=usage)
        return dry.reply(content='done', usage=usage)


class ProbeEdge(V9Edge):
    """V9Edge, except two models behave like the ones the live run met: a model whose tool calls arrive as JSON text (it passes only through the translated retry),
    and a model that never makes a tool call (fails both ways and is set aside)."""

    def __init__(self, text_models=(), silent_models=()):
        super().__init__()
        self.text_models, self.silent_models = tuple(text_models), tuple(silent_models)

    def __call__(self, request):
        model = json.loads(request['body']).get('model', '')
        status, headers, body = super().__call__(request)
        if any(m in model for m in self.silent_models) or any(m in model for m in self.text_models):
            doc = json.loads(body)
            msg = doc['choices'][0]['message']
            calls = msg.get('tool_calls')
            if any(m in model for m in self.silent_models) and calls:
                msg['content'], msg['tool_calls'], doc['choices'][0]['finish_reason'] = 'I will not call a tool.', None, 'stop'
                msg.pop('tool_calls')
            elif calls:
                fn = calls[0]['function']
                msg['content'], doc['choices'][0]['finish_reason'] = json.dumps({'tool': fn['name'], 'arguments': json.loads(fn['arguments'])}), 'stop'
                msg.pop('tool_calls')
            body = json.dumps(doc).encode()
        return status, headers, body


def scenario_benchmark(base, probes=False):
    """The final S01 benchmark plan (issue #150) through the real launch script, gate, driver, real Pi, the real shim and the independent v0.9 checker, with
    stand-in models for all three routes. The plan is built in the scratch clone (nothing is committed to the real repository). All 186 steps, both profiles."""
    def make(work):
        sh(sys.executable, 'scripts/harness_benchmark_plan.py', '--write', 'evidence/harness-bare-check/plan_s01_benchmark_2.json', cwd=work)
    env_py = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
    os.environ['PYTHONPATH'] = str(ROOT / 'src')
    origin, work, plan = scratch_clone(base, 'plan_s01_benchmark_2.json', make_plan=make)
    log = Path(base) / 'benchmark.log'
    stale = git_show(origin, 'config/sarvam_run_claim.json')                  # a copy of the real repository can carry a crashed run's claim: close it the way the owner will
    if stale and json.loads(stale).get('status') in ('active', 'paused_checkpoint'):
        print(sh(sys.executable, 'scripts/harness_claim_close.py', '--run-id', json.loads(stale)['run_id'], '--reason', 'rehearsal: a stale claim in the copy', '--takeover', cwd=work).strip())
    edge = ProbeEdge(text_models=('qwen4',), silent_models=('nemotron',)) if probes else V9Edge()
    with ProviderStandin(edge) as sv, ProviderStandin(edge) as orr, ProviderStandin(edge) as nv:
        urls = {'sarvam': sv.url, 'openrouter': orr.url, 'nvidia': nv.url}
        t0 = time.time()
        p = launch(work, urls, log=log, env_extra={'SCW_BARE_PLAN': 'plan_s01_benchmark_2.json'}, script='scripts/harness_benchmark_run.py')
        code = wait(p, 3 * 3600)
        print('exit code', code, 'seconds', round(time.time() - t0), 'model requests', edge.requests)
    rid = run_id_from(origin)
    ok, claim, state, rows, result, ledger = common_checks(origin, work, rid, plan['queue_length'] - 30 + 2 if probes else plan['queue_length'])     # probes: the silent model's 30 episodes are not run; two translated retry probes are
    ok &= report('the launch script exited 0 and printed FINISHED', code == 0 and b'FINISHED' in log.read_bytes())
    ok &= report('claim finished', (claim or {}).get('status') == 'finished', str((claim or {}).get('status')))
    ok &= report('both profiles ran in every cell', {r.get('arm') for r in rows if r['kind'] == 'episode'} == {'pi_bare', 'full_v3'})
    ok &= report('no extension without the owner (3 repeats only)', all(r['repeat'] <= 3 for r in rows))
    ok &= report('every episode finished within the plan limit', all('timed out' not in str(r.get('stop') or '') for r in rows))
    if probes:
        ex = json.dumps((state or {}).get('excluded'))
        eps = [r for r in rows if r['kind'] == 'episode']
        ok &= report('the model that never calls a tool failed both ways and was set aside, nobody took its place', 'nemotron' in ex and 'qwen4' not in ex and not [r for r in eps if 'nemotron' in r['model']], ex)
        ok &= report('each of those two models had a probe and a translated retry probe', {m: len([r for r in rows if r['kind'] == 'probe' and m in r['model']]) for m in ('nemotron', 'qwen4')} == {'nemotron': 2, 'qwen4': 2})
        qp = [(r.get('translation'), r.get('verdict')) for r in rows if r['kind'] == 'probe' and 'qwen4' in r['model']]
        ok &= report('the JSON-in-text model failed plain, passed through the translator, and then ran all 30 episodes to their end', qp == [(None, 'retry_translated'), ('json_in_text', 'pass')] and len([r for r in eps if 'qwen4' in r['model'] and (r.get('row') or {}).get('completed') is True]) == 30, str(qp))
        ok &= report('the six-model plan still ran every other model in both profiles', len([r for r in eps if not any(m in r['model'] for m in ('nemotron',))]) == 150)
    else:
        ok &= report('every model passed its probe', not (state or {}).get('excluded'), str((state or {}).get('excluded')))
    ok &= report('the pooled result is written, and with identical behaviour the pooled difference is zero',
                 bool(result) and result.get('kind') == 'pooled paired comparison' and result['primary']['pooled_mean_diff'] == 0, str((result or {}).get('primary')))
    print('result', json.dumps({k: (result or {}).get(k) for k in ('primary', 'extension_decision', 'excluded')})[:900])
    return ok


def scenario_small(base):
    """The small test (issue #174) through the real launch script, gate, driver, real Pi, the real shim and the independent v0.9 checker, with stand-in models
    for all three routes: two models, four cases, two repeats, plain Pi against full_v4_v9. The plan is built in the scratch clone."""
    def make(work):
        sh(sys.executable, 'scripts/harness_benchmark_small_plan.py', '--write', 'evidence/harness-bare-check/plan_s01_small_1.json', cwd=work)
    os.environ['PYTHONPATH'] = str(ROOT / 'src')
    origin, work, plan = scratch_clone(base, 'plan_s01_small_1.json', make_plan=make)
    log = Path(base) / 'small.log'
    stale = git_show(origin, 'config/sarvam_run_claim.json')
    if stale and json.loads(stale).get('status') in ('active', 'paused_checkpoint'):
        print(sh(sys.executable, 'scripts/harness_claim_close.py', '--run-id', json.loads(stale)['run_id'], '--reason', 'rehearsal: a stale claim in the copy', '--takeover', cwd=work).strip())
    edge = V9Edge()
    with ProviderStandin(edge) as sv, ProviderStandin(edge) as orr, ProviderStandin(edge) as nv:
        urls = {'sarvam': sv.url, 'openrouter': orr.url, 'nvidia': nv.url}
        t0 = time.time()
        p = launch(work, urls, log=log, env_extra={'SCW_BARE_PLAN': 'plan_s01_small_1.json'}, script='scripts/harness_benchmark_run.py')
        code = wait(p, 2 * 3600)
        print('exit code', code, 'seconds', round(time.time() - t0), 'model requests', edge.requests)
    rid = run_id_from(origin)
    ok, claim, state, rows, result, ledger = common_checks(origin, work, rid, plan['queue_length'])
    ok &= report('the launch script exited 0 and printed FINISHED', code == 0 and b'FINISHED' in log.read_bytes())
    ok &= report('claim finished', (claim or {}).get('status') == 'finished', str((claim or {}).get('status')))
    eps = [r for r in rows if r['kind'] == 'episode']
    ok &= report('32 episodes: 2 models x 4 cases x 2 repeats x 2 arms, and the left-out case never ran', len(eps) == 32 and not [r for r in eps if 'alt-cheaper' in r['fixture_id']], str(len(eps)))
    ok &= report('both arms ran in every cell', {r.get('arm') for r in eps} == {'pi_bare', 'full_v3'})
    ok &= report('no extension: two repeats only', all(r['repeat'] <= 2 for r in rows))
    ok &= report('the full arm ran the plan-first profile and plain Pi the plain one', plan['arm_profiles'] == {'pi_bare': 'pi_bare_v9', 'full_v3': 'full_v4_v9'})
    ok &= report('every model passed its probe', not (state or {}).get('excluded'), str((state or {}).get('excluded')))
    ok &= report('the pooled result is written and the verdict is inconclusive (two models)', bool(result) and result['primary']['verdict'] == 'inconclusive', str((result or {}).get('primary', {}).get('verdict')))
    print('result', json.dumps({k: (result or {}).get(k) for k in ('primary', 'extension_decision', 'excluded')})[:900])
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--scratch', required=True)
    ap.add_argument('--scenario', choices=('clean', 'stress', 'followup', 'gemma_deepseek', 'benchmark', 'benchmark_probes', 'small'), required=True)
    a = ap.parse_args()
    ok = {'clean': scenario_clean, 'stress': scenario_stress, 'followup': scenario_followup, 'gemma_deepseek': scenario_gemma_deepseek, 'benchmark': scenario_benchmark, 'small': scenario_small, 'benchmark_probes': lambda b: scenario_benchmark(b, probes=True)}[a.scenario](a.scratch)
    print('REHEARSAL', a.scenario, 'OK' if ok else 'FOUND PROBLEMS')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
