"""One stage 4 pilot episode: Pi bare, or Pi driven by the manager (issue #60). Same world, shim, checker and replay as `harness_bare_episode`.

The bare arm calls `harness_bare_episode.run_episode` unchanged, so it is the same path the earlier bare runs used. A managed arm starts the same
S01 v0.7 world server and the same Pi, but `harness_manager.ManagedEpisode` sends the prompts. The first message has the same text as the bare arm's.
The result has the shape of `run_episode` plus `manager` (counts and hashes only: no model text, no plan text) so `harness_bare_run.Run` can use it.

No network code and no key here: the caller passes the transports. Pi's process gets no key.
"""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_bare_episode as be  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_context as hx  # noqa: E402
from supplychainworld import harness_manager as hmg  # noqa: E402
from supplychainworld import harness_model_shim as hm  # noqa: E402
from supplychainworld import harness_pi_runner as pr  # noqa: E402
from supplychainworld import harness_pilot as hp  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import world_mcp_v7 as w  # noqa: E402


def arm_switches(arm):
    """(stage 4 switches, base switches for Pi and the context builder, decisions path) for an arm. The bare arm has none."""
    if arm not in hp.ARMS:
        raise bc.BareCheckError('unknown arm %r' % (arm,))
    spec = hp.ARMS[arm]
    if not spec['stage4']:
        return {}, {}, None
    stage4 = dict(spec['stage4'], state_record='on')
    return stage4, {'state_record': 'on'}, hmg.MANAGER_DIR / spec['decisions']


def arm_config_hash(arm):
    """The configuration hash of an arm. The bare arm's is Pi bare's, so it equals every earlier bare run's."""
    from supplychainworld import harness_config as hc
    stage4, _, decisions = arm_switches(arm)
    return hc.config_hash(hmg.build_stage4_config(stage4, decisions) if stage4 else hc.build_config({}))


def run_arm_episode(arm, fixture_id, model, provider, *, transports, keys, workdir, ledger_dir, allowance_inr=None, budget=None, request_cap=None,
                    translation=None, min_interval=0, sleep=time.sleep, pi_timeout=300):
    if arm == 'bare':
        r = be.run_episode(fixture_id, model, provider, transports=transports, keys=keys, workdir=workdir, ledger_dir=ledger_dir,
                           allowance_inr=allowance_inr, budget=budget, request_cap=request_cap, translation=translation, min_interval=min_interval,
                           sleep=sleep, pi_timeout=pi_timeout)
        r['arm'], r['manager'] = 'bare', None
        return r
    stage4, base, decisions = arm_switches(arm)
    if (model, provider) not in {(m['id'], m['provider']) for m in bc.RUNNABLE_MODELS}:
        raise bc.BareCheckError('%s on %s is not one of the models of a committed plan' % (model, provider))
    folder = str(Path(workdir).resolve()).lower()
    names = [fixture_id, *be.FIXTURE_IDS, model, model.split('/')[-1], *(m['id'].split('/')[0] for m in bc.RUNNABLE_MODELS), 'scw', 'supplychain',
             'sarvam', 'oracle', 'manager', 'pilot', *be.ev.PRIVATE_MARKERS]
    named = [x for x in names if x and x.lower() in folder]
    if named:
        raise bc.BareCheckError('the working folder names something the model must not see (%s); refusing before any request' % ', '.join(sorted(set(named))))
    fixture = w.fixture_by_id(fixture_id)
    plan_on = stage4.get('plan', 'off') != 'off'
    cap = request_cap or hp.managed_request_cap(fixture_id, plan_on)
    if provider == 'sarvam':
        if not isinstance(budget, bc.RunBudget) or allowance_inr is not None:
            raise bc.BareCheckError('a Sarvam episode needs a RunBudget and takes no fixed allowance')
        ok, why = budget.may_start_sarvam_episode(sat.status()['spent_inr'], cap)
        if not ok:
            raise bc.BareCheckError('not started: %s' % why)
        allowance_inr = budget.episode_cap(sat.status()['spent_inr'])
    elif allowance_inr is None:
        allowance_inr = 1.0
    entry = {'id': model, 'provider': provider}
    if translation:
        entry['translation'] = translation
    plan = hm.Plan([entry], cap_inr=allowance_inr, max_requests=cap, max_output_tokens=be.MAX_OUTPUT_TOKENS)
    seen = []

    def recording(base_transport):
        def call(request):
            seen.append(request['body'])
            return base_transport(request)
        return call

    shim = hm.ModelShim(plan, {p: recording(t) for p, t in transports.items()}, keys=keys, min_interval=min_interval, sleep=sleep, ledger_dir=str(ledger_dir))
    started, stop, summary, managed = time.monotonic(), None, None, None
    spent0 = shim.spend.spent_inr
    world_dir = Path(workdir) / 'world'
    try:
        with hm.ShimServer(shim) as srv:
            env = {'PYTHONPATH': str(ROOT / 'src')}
            builder = hx.ContextBuilder(base, fixture_id=fixture_id)
            builder.observe(w.WorldSession(fixture).initial_observation())
            try:
                with pr.PiRpcSession(base_url=srv.base_url, model_id=model, workdir=str(Path(workdir) / 'w'), mcp_command=sys.executable, mcp_env=env,
                                     timeout=pi_timeout, api_key=srv.token, switches=base,
                                     mcp_args=['-m', 'supplychainworld.world_mcp_v7', '--fixture', fixture_id, '--dir', str(world_dir)]) as s:
                    managed = hmg.ManagedEpisode(s, builder, stage4, decisions_path=decisions, first_prompt=be.first_prompt(fixture),
                                                 max_decisions=cap)
                    summary = managed.run()
            except pr.PiError as exc:
                stop = 'pi_error: %s' % str(exc)[:200]
                summary = managed.summary() if managed is not None else None
            except hx.ContextLeak as exc:
                stop = 'pi_error: a prompt was refused before it was sent (%s)' % str(exc)[:120]
        accounting = shim.accounting()
    finally:
        shim.close()
    a = accounting[provider]
    if a.get('stopped'):
        stop = stop or 'provider_stopped: %s' % a['stopped']
    limited = (a.get('model_stopped') or {}).get(model)
    if limited and 'HTTP 429' in str(limited) and not a.get('stopped'):
        stop = stop or 'provider_limited: %s' % limited
    elif limited:
        stop = stop or 'provider_stopped: %s' % limited
    if a['requests'] > len(seen):
        stop = stop or 'not_sent: a request was refused before it left (request cap or INR cap)'
    if provider == 'sarvam' and budget is not None:
        budget.note_sarvam_requests(a['requests'])
    episode = world_dir / w.EPISODE
    graded = be.grade(fixture, episode, seen) if episode.exists() else None
    if graded is None:
        stop = stop or 'no_world_record'
    log = list(shim.request_log)
    if summary and summary['stop'] not in ('complete', None) and not stop:
        stop = 'manager: %s' % summary['stop']
    if not (graded and graded.get('completed')) and not stop:
        stop = 'unexplained_incomplete: %d requests logged' % len(log)
    return {'fixture_id': fixture_id, 'model': model, 'provider': provider, 'arm': arm, 'grade': graded, 'accounting': accounting,
            'request_log': log, 'sessions_dir': str(Path(workdir) / 'w' / 'sessions'), 'manager': summary,
            'inr_this_episode': round(accounting['sarvam']['inr_spent'] - spent0, 6) if provider == 'sarvam' else 0.0,
            'requests': len(seen), 'request_bytes': [len(b) for b in seen], 'stop': stop, 'seconds': round(time.monotonic() - started, 1)}


def build_episode_fn(transports, keys, scratch, diag_dir=None):
    """The episode function `harness_pilot.PilotRun` calls. Each episode gets a folder with a neutral name (Pi tells the model its working folder)."""
    import harness_bare_run as script
    counter = iter(range(1, 10 ** 6))

    def episode_fn(step, budget, translation):
        d = Path(scratch) / ('ep%04d' % next(counter))
        d.mkdir(parents=True, exist_ok=True)
        result = run_arm_episode(step.get('arm', 'bare'), step['fixture_id'], step['model'], step['provider'], transports=transports, keys=keys, workdir=d,
                                 ledger_dir=d / 'ledger', budget=budget if step['provider'] == 'sarvam' else None, translation=translation)
        script.keep_session_log(result, step, diag_dir, d.name)
        return result
    return episode_fn
