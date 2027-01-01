"""One episode of the final S01 benchmark, for either profile (plain Pi or the full harness), on the v0.7 world (rehearsal) or the v0.9 world (the benchmark).

Same shim, same guards and same independent checker as `harness_pilot_episode`; what is new is that one function serves both profiles
(`harness_managed_episode.run_agent` sends the first message alone when the manager is off, which is plain Pi), the world and its profile names are a table
(`WORLDS`), the whole-episode time limit is the plan's 1,200 s, and v0.9 records are graded by `episode_grade.grade_episode` (checker and replay of the record's own
schema). No network code and no key here: the caller passes the transports. Pi's process gets no key.
"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_bare_episode as be  # noqa: E402
from supplychainworld import eval19_v5 as v5  # noqa: E402
from supplychainworld import episode_grade as eg  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_managed_episode as hme  # noqa: E402
from supplychainworld import harness_model_shim as hm  # noqa: E402
from supplychainworld import harness_profiles as hprof  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import sarvam_prices_advisor as sap  # noqa: E402
from supplychainworld import world_mcp_v7 as w7  # noqa: E402
from supplychainworld import world_mcp_v9 as w9  # noqa: E402

# world -> how to build it: profile name suffix, fixture lookup, first observation, the world record's file name
WORLDS = {
    'v0.7': {'suffix': '', 'fixture_by_id': w7.fixture_by_id, 'first_obs': lambda f: w7.WorldSession(f).initial_observation(), 'episode': w7.EPISODE, 'harbor_version': 'v07', 'names': {'pi_bare': 'pi_bare', 'full_v3': 'full_v1'}},
    'v0.9': {'suffix': '_v9', 'fixture_by_id': w9.fixture_by_id, 'first_obs': lambda f: w9.WorldSessionV9(f).initial_observation(), 'episode': w9.EPISODE, 'harbor_version': 'v09', 'names': {'pi_bare': 'pi_bare_v9', 'full_v3': 'full_v3_v9'}},
    # the small test (issue #174): the same world and checker, the benchmark's arm label 'full_v3' run as the plan-first profile full_v4_v9 (the plan's arm_profiles says so)
    'v0.9s': {'suffix': '_v9', 'fixture_by_id': w9.fixture_by_id, 'first_obs': lambda f: w9.WorldSessionV9(f).initial_observation(), 'episode': w9.EPISODE, 'harbor_version': 'v09', 'names': {'pi_bare': 'pi_bare_v9', 'full_v3': 'full_v4_v9'}},
}


def profile_name(profile, world):
    """The committed profile for a benchmark profile on a world: plain Pi and the full harness, with the world's tool set."""
    if profile not in hb.PROFILE_ORDER or world not in WORLDS:
        raise bc.BareCheckError('unknown profile %r or world %r' % (profile, world))
    return WORLDS[world]['names'][profile]       # v0.7 has no full_v3: its 'full' name is the old full_v1, for the rehearsal worlds only


def profile_config_hash(profile, world):
    return hprof.config_hash_for(profile_name(profile, world))


def request_cap(profile, fixture_id, world_name, fixtures):
    """The per-episode request cap the plan commits to (`hb.episode_request_cap`), from the world's own horizon."""
    horizon = {f: WORLDS[world_name]['fixture_by_id'](f)['horizon_days'] for f in fixtures}
    return hb.episode_request_cap({'horizon_days': horizon}, fixture_id, profile)


def grade_world(world, fixture, episode_path, bodies):
    """The independent checker's verdict on the world's own record, as the small dict `be.row_for_decide` reads. v0.7 uses the bare grader unchanged;
    v0.9 uses `episode_grade` and counts the attempts from the record itself. No pass flag from the simulator is read."""
    if world == 'v0.7':
        return be.grade(fixture, episode_path, bodies)
    ep = json.loads(Path(episode_path).read_text())
    t, horizon = ep['transcript'], fixture['horizon_days']
    g = eg.grade_episode(fixture['fixture_id'], episode_path)
    attempts = t['attempts']
    cats, tools = {}, {}
    for a in attempts:
        tools[a['tool']] = tools.get(a['tool'], 0) + 1
        if not a['accepted']:
            cats[a['category']] = cats.get(a['category'], 0) + 1
    refused_card = [a for a in attempts if a['tool'] == 'read_scorecard' and not a['accepted']]
    zero = [a for a in attempts if a['accepted'] and a['tool'] in ('release_production', 'commit_recovery')
            and isinstance(a['arguments'].get('quantity'), int) and a['arguments']['quantity'] < 1]
    card = t.get('scorecard')
    return {'status': t['status'], 'completed': g['completed'], 'attempts': len(attempts), 'no_attempts': not attempts,
            'valid_actions': sum(1 for a in attempts if a['accepted']),
            'invalid_actions': sum(1 for a in attempts if not a['accepted'] and a['category'] != 'agent_error'),
            'agent_errors': sum(1 for a in attempts if a['category'] == 'agent_error'),
            'invalid_by_category': cats, 'tool_use': tools,
            'scenario_change_counts': {'scorecard_refusals': len(refused_card),
                                       'final_day_scorecard_refusals': sum(1 for a in refused_card if a['day'] == horizon),
                                       'zero_quantity_accepted': len(zero)},
            'verifier_feasible': g['verifier_feasible'], 'verifier_complete': g['completed'], 'hard_violation_codes': g['violations'],
            'replay_reproduced': g['replay_reproduced'], 'replay_differences': g['replay_differences'],
            'observation_leaks': list(g['observation_leaks']) + be.scan_requests(fixture, bodies),
            'metrics': {m: v5._get(card, path) for m, (path, _, _) in v5.METRICS.items()} if card else None}


def run_profile_episode(profile, fixture_id, model, provider, *, world='v0.9', fixtures=None, transports, keys, workdir, ledger_dir, allowance_inr=None,
                        budget=None, translation=None, min_interval=0, sleep=time.sleep, pi_timeout=hb.EPISODE_TIMEOUT_S, harbor_run=None, assumed_prices=None):
    name = profile_name(profile, world)
    spec = WORLDS[world]
    if (model, provider) not in {(m['id'], m['provider']) for m in bc.RUNNABLE_MODELS}:
        raise bc.BareCheckError('%s on %s is not one of the models of a committed plan' % (model, provider))
    fixture = spec['fixture_by_id'](fixture_id)
    ids = list(fixtures or [fixture_id])
    folder = str(Path(workdir).resolve()).lower()
    names = [fixture_id, *ids, model, model.split('/')[-1], *(m['id'].split('/')[0] for m in bc.RUNNABLE_MODELS), 'scw', 'supplychain', 'sarvam', 'oracle',
             'manager', 'pilot', 'benchmark', *be.ev.PRIVATE_MARKERS]
    named = [x for x in names if x and x.lower() in folder]
    if named:
        raise bc.BareCheckError('the working folder names something the model must not see (%s); refusing before any request' % ', '.join(sorted(set(named))))
    cap = request_cap(profile, fixture_id, world, ids)
    advisor_model = hprof.advisor_model_for(name, None)
    if advisor_model and 'sarvam' not in transports:
        raise bc.BareCheckError('the full profile asks the advisor on Sarvam, and there is no Sarvam route; refusing before any request')
    if provider == 'sarvam' or advisor_model:        # advice spends Sarvam INR whatever the agent's own model: the same budget, ledger and cap
        if not isinstance(budget, bc.RunBudget) or allowance_inr is not None:
            raise bc.BareCheckError('a Sarvam episode (or one with the Sarvam advisor) needs a RunBudget and takes no fixed allowance')
        ok, why = budget.may_start_sarvam_episode(sat.status()['spent_inr'], cap)
        if not ok:
            raise bc.BareCheckError('not started: %s' % why)
        allowance_inr = budget.episode_cap(sat.status()['spent_inr'])
    elif allowance_inr is None:
        allowance_inr = 1.0
    entry = {'id': model, 'provider': provider}
    if translation:
        entry['translation'] = translation
    entries = [entry]
    plan_kw = {}
    if advisor_model:
        entries.append({'id': advisor_model, 'provider': 'sarvam', 'role': 'advisor'})
        plan_kw['advisor_price_sha256'] = sap.price_table_hash()
    if assumed_prices:      # ASSUMED prices (a stated assumption): the shim's ledger counts these models at them, never at the cheaper pinned price
        plan_kw['assumed_prices'] = {k: tuple(v) for k, v in assumed_prices['prices'].items()}
        plan_kw['assumed_prices_sha256'] = assumed_prices['sha256']
    plan = hm.Plan(entries, cap_inr=allowance_inr, max_requests=cap, max_output_tokens=hme.OUTPUT_TOKENS, **plan_kw)
    seen = []
    started = time.monotonic()
    hit = {'deadline': False}
    refusal = (408, {'Content-Type': 'application/json'}, json.dumps({'error': {'message': 'episode time limit reached', 'code': 408}}).encode())

    def recording(base_transport):
        def call(request):
            if time.monotonic() - started >= pi_timeout:         # ONE wall-clock limit for the whole episode, for both profiles: Pi's own limit is per prompt
                hit['deadline'] = True
                return refusal
            seen.append(request['body'])
            return base_transport(request)
        return call

    shim = hm.ModelShim(plan, {p: recording(t) for p, t in transports.items()}, keys=keys, min_interval=min_interval, sleep=sleep, ledger_dir=str(ledger_dir))
    stop, summary = None, None
    spent0 = shim.spend.spent_inr
    world_dir = Path(workdir) / 'world'
    first = 'The plant is open. First observation:\n' + json.dumps(spec['first_obs'](fixture))
    try:
        with hm.ShimServer(shim) as srv:
            if harbor_run is None:
                summary, stop = hme.run_agent(name, fixture_id, first, spec['first_obs'](fixture), base_url=srv.base_url, token=srv.token, model_id=model,
                                              workdir=workdir, world_dir=world_dir, max_decisions=cap, pi_timeout=pi_timeout, max_tokens=hme.OUTPUT_TOKENS)
            else:
                # Inside Harbor: the container has no network and reaches this shim only through a unix socket the Harbor script bridges to
                # the port. The shim, the token, the ledger and the cap stay HERE on the host: the container never sees a key or a ledger.
                port = int(srv.base_url.rsplit(':', 1)[1].split('/')[0])
                out = Path(workdir) / 'harbor'
                res = harbor_run(fixture_id=fixture_id, profile=name, model_id=model, port=port, token=srv.token, out=out,
                                 timeout_sec=pi_timeout, world_version=spec['harbor_version'])
                summary, stop = None, (res or {}).get('driver_stop')
                hbor = res or {}
                if hbor.get('episode_json') and Path(hbor['episode_json']).exists():
                    world_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(hbor['episode_json'], world_dir / spec['episode'])
                if hbor.get('reward') is None and not hbor.get('episode_json') and not stop:
                    # no verdict AND no world record AND no reason from the driver: OUR machine cut the trial off (container or daemon died). That is not the
                    # model's result and is not scored: the run is interrupted, resumable, and the episode is rerun once from the start.
                    sarvam_n = shim.accounting()['sarvam']['requests']      # the agent's own and the advisor's Sarvam requests alike
                    raise hb.MachineCutOff('the Harbor trial produced no verdict and no world record', sarvam_requests=sarvam_n)
        accounting = shim.accounting()
    finally:
        shim.close()
    a = accounting[provider]
    if not hit['deadline'] and stop and stop.startswith('pi_error') and 'timed out' in stop and time.monotonic() - started >= pi_timeout - 1.0:
        hit['deadline'] = True          # Pi's own limit is per prompt and equals the plan's limit: when it fires at the limit it is the episode's timeout, not a harness loss
    if hit['deadline']:
        stop = 'timed out after %ds (the plan\'s limit for the whole episode)' % pi_timeout       # replaces a pi_error caused by the refusal: a timeout is not a harness loss
    if a.get('stopped') and not hit['deadline']:
        stop = stop or 'provider_stopped: %s' % a['stopped']
    limited = (a.get('model_stopped') or {}).get(model)
    if limited and 'HTTP 429' in str(limited) and not a.get('stopped'):
        stop = stop or 'provider_limited: %s' % limited
    elif limited:
        stop = stop or 'provider_stopped: %s' % limited
    if a['requests'] > len(seen):
        stop = stop or 'not_sent: a request was refused before it left (request cap or INR cap)'
    if (provider == 'sarvam' or advisor_model) and budget is not None:
        budget.note_sarvam_requests(accounting['sarvam']['requests'])
    episode = world_dir / spec['episode']
    graded = grade_world(world, fixture, episode, seen) if episode.exists() else None
    if graded is None:
        stop = stop or 'no_world_record'
    log = list(shim.request_log)
    if not (graded and graded.get('completed')) and not stop:
        stop = 'unexplained_incomplete: %d requests logged' % len(log)
    seconds = round(time.monotonic() - started, 1)
    return {'fixture_id': fixture_id, 'model': model, 'provider': provider, 'arm': profile, 'grade': graded, 'accounting': accounting,
            'request_log': log, 'sessions_dir': str(Path(workdir) / 'w' / 'sessions'), 'manager': summary,
            'inr_this_episode': round(accounting['sarvam']['inr_spent'] - spent0, 6) if (provider == 'sarvam' or advisor_model) else 0.0,
            'advisor_inr': accounting['sarvam'].get('advisor_inr', 0.0), 'advisor_requests': accounting['sarvam'].get('advisor_requests', 0),
            'requests': len(seen), 'request_bytes': [len(b) for b in seen], 'stop': stop, 'seconds': seconds}


def build_episode_fn(transports, keys, scratch, world='v0.9', fixtures=None, diag_dir=None, harbor_run=None, assumed_prices=None):
    """The episode function `harness_benchmark.BenchmarkRun` calls. Each episode gets a folder with a neutral name (Pi tells the model its working folder)."""
    import harness_bare_run as script
    counter = iter(range(1, 10 ** 6))

    def episode_fn(step, budget, translation):
        d = Path(scratch) / ('ep%04d' % next(counter))
        d.mkdir(parents=True, exist_ok=True)
        result = run_profile_episode(hb.step_arm(step), step['fixture_id'], step['model'], step['provider'], world=world, fixtures=fixtures, transports=transports,
                                     keys=keys, workdir=d, ledger_dir=d / 'ledger', budget=budget,
                                     translation=translation, harbor_run=harbor_run, assumed_prices=assumed_prices)
        script.keep_session_log(result, step, diag_dir, d.name)
        return result
    return episode_fn
