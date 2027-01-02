"""One episode of the v1 comparison (basic, one-step only, full v1) on the v0.9 world, with the same shim, limits and checker for every arm.

The v1 twin of `harness_benchmark_episode.run_profile_episode` (left as it is). What it keeps the same across arms, so the comparison is fair:
the model route and its guards, the whole-episode time limit, the 16,384-token reply limit, the per-episode request cap (6 a day times the game's days,
the basic arm's own rule), the stop at game end, saved logs, and the independent checker on the world's own record. What differs is only the harness.
The adviser's few calls (at most 3) are a separate role on the Sarvam route: the shim's cap for the full arm is the cap plus that allowance, while the manager
stops asking the model at the cap, so the model's own requests are limited the same in every arm.

No network code and no key here: the caller passes the transports. `harbor_run=None` plays in this process (the rehearsal and the tests); a function plays
inside the sealed container. Every arm goes through the same function, so all three run the same way."""
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_benchmark_episode as hbe  # noqa: E402
from supplychainworld import harness_advisor as ha  # noqa: E402
from supplychainworld import advisor_shim_client as asc  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_managed_episode as hme  # noqa: E402
from supplychainworld import harness_model_shim as hm  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import sarvam_prices_advisor as sap  # noqa: E402
from supplychainworld import v1_cases as vcases  # noqa: E402
from supplychainworld import v1_episode as ep  # noqa: E402
from supplychainworld import world_mcp_v9 as w9  # noqa: E402

ARMS = {'basic': {'profile': 'pi_bare_v9', 'advisor': False}, 'onestep': {'profile': 'onestep_v9', 'advisor': False}, 'full': {'profile': 'full_v5_v9', 'advisor': True}}
ADVISOR_MODEL = 'glm5.3'
ADVISOR_ALLOWANCE = 3                 # the adviser's own requests (PROVISIONAL, needs practitioner value: the spec's limit of three a game)
WORLD = hbe.WORLDS['v0.9']


def model_request_cap(fixture_id):
    """The cap on the MODEL's own requests per episode, the same for every arm."""
    return ep.request_cap(fixture_id)


def shim_cap(arm, fixture_id):
    return model_request_cap(fixture_id) + (ADVISOR_ALLOWANCE if ARMS[arm]['advisor'] else 0)


def allow_advisor(transports, advisor_model):
    """The live Sarvam transport passes only the models of the committed run plans, and the adviser's model is not one of them: in trial 7a0e4844590b every ask was
    refused there ("not one of the plan's models", 403, not sent) and none was answered. The full arm adds its own adviser model to that one transport's list, and
    nothing else. A transport without a list (a fake in a test) is left as it is."""
    t = transports.get('sarvam')
    models = getattr(t, 'models', None)
    if isinstance(models, frozenset) and advisor_model not in models:
        t.models = models | {advisor_model}


def run_arm_episode(arm, fixture_id, model, provider, *, transports, keys, workdir, ledger_dir, budget=None, allowance_inr=None, min_interval=0, sleep=time.sleep,
                    pi_timeout=hb.EPISODE_TIMEOUT_S, harbor_run=None):
    if arm not in ARMS:
        raise bc.BareCheckError('unknown arm %r' % (arm,))
    spec = ARMS[arm]
    advisor_model = ADVISOR_MODEL if spec['advisor'] else None
    if (model, provider) not in {(m['id'], m['provider']) for m in bc.RUNNABLE_MODELS}:
        raise bc.BareCheckError('%s on %s is not one of the models of a committed plan' % (model, provider))
    if advisor_model and 'sarvam' not in transports:
        raise bc.BareCheckError('the full arm asks the adviser on Sarvam and there is no Sarvam route; refusing before any request')
    vcases.install()
    fixture = vcases.fixture_by_id(fixture_id)
    folder = str(Path(workdir).resolve()).lower()
    named = [x for x in (fixture_id, model, model.split('/')[-1], 'scw', 'supplychain', 'sarvam', 'oracle', 'manager', 'benchmark', 'v1', 'full', 'basic', 'onestep')
             if x and x.lower() in folder]
    if named:
        raise bc.BareCheckError('the working folder names something the model must not see (%s); refusing before any request' % ', '.join(sorted(set(named))))
    cap = shim_cap(arm, fixture_id)
    if advisor_model:
        allow_advisor(transports, advisor_model)
    if provider == 'sarvam' or advisor_model:
        if not isinstance(budget, bc.RunBudget) or allowance_inr is not None:
            raise bc.BareCheckError('a Sarvam episode (or one with the Sarvam adviser) needs a RunBudget and takes no fixed allowance')
        ok, why = budget.may_start_sarvam_episode(sat.status()['spent_inr'], cap)
        if not ok:
            raise bc.BareCheckError('not started: %s' % why)
        allowance_inr = budget.episode_cap(sat.status()['spent_inr'])
    elif allowance_inr is None:
        allowance_inr = 1.0
    entries = [{'id': model, 'provider': provider}]
    plan_kw = {}
    if advisor_model:
        entries.append({'id': advisor_model, 'provider': 'sarvam', 'role': 'advisor'})
        plan_kw['advisor_price_sha256'] = sap.price_table_hash()
    plan = hm.Plan(entries, cap_inr=allowance_inr, max_requests=cap, max_output_tokens=hme.OUTPUT_TOKENS, **plan_kw)
    seen, started, hit, sessions_dir = [], time.monotonic(), {'deadline': False}, None
    refusal = (408, {'Content-Type': 'application/json'}, json.dumps({'error': {'message': 'episode time limit reached', 'code': 408}}).encode())

    def recording(base_transport):
        def call(request):
            if time.monotonic() - started >= pi_timeout:
                hit['deadline'] = True
                return refusal
            seen.append(request['body'])
            return base_transport(request)
        return call

    shim = hm.ModelShim(plan, {p: recording(t) for p, t in transports.items()}, keys=keys, min_interval=min_interval, sleep=sleep, ledger_dir=str(ledger_dir))
    stop, summary, spent0 = None, None, shim.spend.spent_inr
    world_dir = Path(workdir) / 'world'
    try:
        with hm.ShimServer(shim) as srv:
            if harbor_run is None:
                if arm == 'basic':
                    first = 'The plant is open. First observation:\n' + json.dumps(WORLD['first_obs'](fixture))
                    summary, stop = hme.run_agent(spec['profile'], fixture_id, first, WORLD['first_obs'](fixture), base_url=srv.base_url, token=srv.token, model_id=model,
                                                  workdir=workdir, world_dir=world_dir, max_decisions=cap, pi_timeout=pi_timeout, max_tokens=hme.OUTPUT_TOKENS)
                else:
                    advisor = ha.Advisor('on_request', advisor_model, asc.ShimAdvisor(srv.base_url, srv.token), str(Path(workdir) / 'advice'), fixture_id=fixture_id) if advisor_model else None
                    (Path(workdir) / 'advice').mkdir(parents=True, exist_ok=True)
                    summary = ep.run_episode(fixture_id, spec['profile'], base_url=srv.base_url, model_id=model, out_dir=world_dir, advisor=advisor, pi_timeout=pi_timeout,
                                             max_requests=model_request_cap(fixture_id), api_key=srv.token)
                    stop = None if summary['stats']['stop'] == 'complete' else summary['stats']['stop']
            else:
                port = int(srv.base_url.rsplit(':', 1)[1].split('/')[0])
                res = harbor_run(fixture_id=fixture_id, profile=spec['profile'], model_id=model, port=port, token=srv.token, out=Path(workdir) / 'harbor',
                                 timeout_sec=pi_timeout, advisor_model=advisor_model) or {}
                stop = res.get('driver_stop')
                trial = Path(res['trial_dir']) if res.get('trial_dir') else None
                if trial is not None:
                    if (trial / 'agent' / 'pi_session').is_dir():
                        sessions_dir = str(trial / 'agent' / 'pi_session')         # Harbor keeps Pi's log in the job folder, not in the run's own folder
                    try:
                        summary = json.loads((trial / 'agent' / 'v1' / 'summary.json').read_text())
                    except (OSError, ValueError):
                        summary = None
                if stop == 'complete':
                    stop = None
                if res.get('episode_json') and Path(res['episode_json']).exists():
                    world_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(res['episode_json'], world_dir / WORLD['episode'])
                if res.get('reward') is None and not res.get('episode_json') and not stop:
                    raise hb.MachineCutOff('the Harbor trial produced no verdict and no world record', sarvam_requests=shim.accounting()['sarvam']['requests'])
        accounting = shim.accounting()
    finally:
        shim.close()
    a = accounting[provider]
    if hit['deadline']:
        stop = "timed out after %ds (the plan's limit for the whole episode)" % pi_timeout
    if a.get('stopped') and not hit['deadline']:
        stop = stop or 'provider_stopped: %s' % a['stopped']
    limited = (a.get('model_stopped') or {}).get(model)
    if limited:
        stop = stop or ('provider_limited: %s' % limited if 'HTTP 429' in str(limited) and not a.get('stopped') else 'provider_stopped: %s' % limited)
    if (provider == 'sarvam' or advisor_model) and budget is not None:
        budget.note_sarvam_requests(accounting['sarvam']['requests'])
    episode = world_dir / WORLD['episode']
    graded = hbe.grade_world('v0.9', fixture, episode, seen) if episode.exists() else None
    if graded is None:
        stop = stop or 'no_world_record'
    if not (graded and graded.get('completed')) and not stop:
        stop = 'unexplained_incomplete: %d requests logged' % len(shim.request_log)
    return {'fixture_id': fixture_id, 'model': model, 'provider': provider, 'arm': arm, 'profile': spec['profile'], 'grade': graded, 'accounting': accounting,
            'request_log': list(shim.request_log), 'manager': summary, 'stop': stop, 'requests': len(seen), 'request_bytes': [len(b) for b in seen],
            'model_request_cap': model_request_cap(fixture_id), 'shim_request_cap': cap,
            'inr_this_episode': round(accounting['sarvam']['inr_spent'] - spent0, 6) if (provider == 'sarvam' or advisor_model) else 0.0,
            'advisor_inr': accounting['sarvam'].get('advisor_inr', 0.0), 'advisor_requests': accounting['sarvam'].get('advisor_requests', 0),
            'advisor_answered': ((summary or {}).get('stats') or {}).get('advisor_calls', 0) if advisor_model else 0, 'sessions_dir': sessions_dir,
            'seconds': round(time.monotonic() - started, 1)}


def build_episode_fn(transports, keys, scratch, diag_dir=None, harbor_run=None):
    """The episode function `V1Run` calls. Each episode gets a folder with a neutral name (Pi tells the model its working folder)."""
    import harness_bare_run as script
    counter = iter(range(1, 10 ** 6))

    def episode_fn(step, budget, translation):
        d = Path(scratch) / ('ep%04d' % next(counter))
        d.mkdir(parents=True, exist_ok=True)
        result = run_arm_episode(step['arm'], step['fixture_id'], step['model'], step['provider'], transports=transports, keys=keys, workdir=d, ledger_dir=d / 'ledger',
                                 budget=budget, harbor_run=harbor_run)
        result['sessions_dir'] = result.get('sessions_dir') or str(d / 'w' / 'sessions')
        script.keep_session_log(result, step, diag_dir, d.name)
        return result
    return episode_fn
