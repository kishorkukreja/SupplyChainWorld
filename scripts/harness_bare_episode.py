"""One Pi bare episode on the S01 v0.7 world, through the model shim, graded by the independent v0.7 checker (issue: Pi bare check plan).

This is the single entry point for an episode, used by the mocked dry run today and by the live run later: the caller passes the base
transports (mocks in the dry run, real ones in a live run that needs Kish's go and the committed plan). This file has no network
code and never reads a key itself. Pi's process gets no `*_API_KEY` or `*_TOKEN` variable (the runner strips them).

An episode ends when Pi settles, when the per-episode request cap is reached (the shim refuses the next request), or when Pi stops
answering. The result always says which. The world's own record (`episode.json`) is the evidence; the checker and replay read only it.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from supplychainworld import eval19 as ev  # noqa: E402
from supplychainworld import eval19_v5 as v5  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_model_shim as hm  # noqa: E402
from supplychainworld import harness_pi_runner as pr  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import world_mcp_v7 as w  # noqa: E402
from supplychainworld.agent_runner_v7 import replay_v7  # noqa: E402
from supplychainworld.dynamic_demo_v7 import factory  # noqa: E402
from supplychainworld.dynamic_verifier_v7 import check_observations_for_leaks, verify_run  # noqa: E402

FIXTURE_IDS = ('s07-sudden-5d', 's07-warned-delayed-10d', 's07-warned-no-delay-10d', 's07-multitier-cancel-10d', 's07-alt-cheaper-10d')
MAX_OUTPUT_TOKENS = 8192                    # the length-aware ceiling eval19-5 used (4096 first, then up to 8192)


def first_prompt(fixture):
    return 'The plant is open. First observation:\n' + json.dumps(w.WorldSession(fixture).initial_observation())


def episode_request_cap(fixture):
    """Worst case of model calls in one episode, as in eval19-5: six per day of the horizon (length nudges included)."""
    return 6 * fixture['horizon_days']


def scan_requests(fixture, bodies):
    """Leak scan over every request body the model was sent (system prompt, tool schemas, every message and tool result)."""
    problems = []
    for i, raw in enumerate(bodies):
        text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw)
        for marker in list(ev.PRIVATE_MARKERS) + [fixture['fixture_id']]:
            if marker in text:
                problems.append('request %d contains private marker %r' % (i, marker))
        try:
            body = json.loads(text)
        except ValueError:
            continue
        for m in body.get('messages', []):
            content = m.get('content')
            if isinstance(content, str):
                try:
                    v5._walk_keys(json.loads(content), 'request %d' % i, problems)
                except ValueError:
                    pass
    return problems


def grade(fixture, episode_path, bodies):
    """The checker's verdict on the world's own record. Returns a small dict; no pass flag from the simulator is read."""
    ep = json.loads(Path(episode_path).read_text())
    t, scenario, horizon = ep['transcript'], fixture['scenario'], fixture['horizon_days']
    complete = t['status'] == 'complete'
    report = verify_run(scenario, ep['history'], t, horizon_days=horizon, scorecard=ep['scorecard'] if complete else None)
    ok, diffs = replay_v7(t, factory(fixture))
    attempts = t['attempts']
    cats, tools = {}, {}
    for a in attempts:
        tools[a['tool']] = tools.get(a['tool'], 0) + 1
        if not a['accepted']:
            cats[a['category']] = cats.get(a['category'], 0) + 1
    card = t.get('scorecard')
    refused_card = [a for a in attempts if a['tool'] == 'read_scorecard' and not a['accepted']]
    zero_accepted = [a for a in attempts if a['accepted'] and a['tool'] in ('release_production', 'commit_recovery')
                     and isinstance(a['arguments'].get('quantity'), int) and a['arguments']['quantity'] < 1]
    return {'status': t['status'], 'completed': complete, 'attempts': len(attempts), 'no_attempts': not attempts,
            'valid_actions': sum(1 for a in attempts if a['accepted']),
            'invalid_actions': sum(1 for a in attempts if not a['accepted'] and a['category'] != 'agent_error'),
            'agent_errors': sum(1 for a in attempts if a['category'] == 'agent_error'),
            'invalid_by_category': cats, 'tool_use': tools,
            'scenario_change_counts': {'scorecard_refusals': len(refused_card),
                                       'final_day_scorecard_refusals': sum(1 for a in refused_card if a['day'] == horizon),
                                       'zero_quantity_accepted': len(zero_accepted)},
            'verifier_feasible': report.feasible, 'verifier_complete': report.complete, 'hard_violation_codes': report.codes(),
            'replay_reproduced': ok, 'replay_differences': diffs,
            'observation_leaks': list(check_observations_for_leaks(scenario, ep['views'])) + scan_requests(fixture, bodies) if 'views' in ep
            else scan_requests(fixture, bodies),
            'metrics': {m: v5._get(card, path) for m, (path, _, _) in v5.METRICS.items()} if card else None}


def run_episode(fixture_id, model, provider, *, transports, keys, workdir, ledger_dir, allowance_inr=None, budget=None, request_cap=None,
                translation=None, min_interval=0, sleep=time.sleep, pi_timeout=300):
    """Run one episode. `transports` maps provider -> base transport (a mock in the dry run). `keys` maps provider -> key (held here
    only, never given to Pi). Returns {'grade', 'accounting', 'requests', 'bodies_bytes', 'stop', 'seconds'}.

    Only the six models of the plan can run. A Sarvam episode needs `budget`, a `RunBudget` shared by every episode of the run: it is
    given what is left of the run allowance (never the whole allowance again), and does not start when nothing is left. A fixed
    `allowance_inr` is accepted only for an OpenRouter episode, where no INR can be spent."""
    if (model, provider) not in {(m['id'], m['provider']) for m in bc.RUNNABLE_MODELS}:
        raise bc.BareCheckError('%s on %s is not one of the models of a committed plan' % (model, provider))
    folder = str(Path(workdir).resolve()).lower()           # Pi tells the model its working folder in every request
    names = [fixture_id, *FIXTURE_IDS, model, model.split('/')[-1], *(m['id'].split('/')[0] for m in bc.RUNNABLE_MODELS), 'scw', 'supplychain', 'sarvam', 'oracle', *ev.PRIVATE_MARKERS]
    named = [x for x in names if x and x.lower() in folder]
    if named:
        raise bc.BareCheckError('the working folder names something the model must not see (%s); refusing before any request' % ', '.join(sorted(set(named))))
    if provider == 'sarvam':
        if not isinstance(budget, bc.RunBudget) or allowance_inr is not None:
            raise bc.BareCheckError('a Sarvam episode needs a RunBudget and takes no fixed allowance')
        ok, why = budget.may_start_sarvam_episode(sat.status()['spent_inr'], episode_request_cap(w.fixture_by_id(fixture_id)))
        if not ok:
            raise bc.BareCheckError('not started: %s' % why)
        allowance_inr = budget.episode_cap(sat.status()['spent_inr'])
    elif allowance_inr is None:
        allowance_inr = 1.0                                 # unused: an OpenRouter plan has no Sarvam model, so no INR can be reserved
    fixture = w.fixture_by_id(fixture_id)
    cap = request_cap or episode_request_cap(fixture)
    entry = {'id': model, 'provider': provider}
    if translation:
        entry['translation'] = translation
    plan = hm.Plan([entry], cap_inr=allowance_inr, max_requests=cap, max_output_tokens=MAX_OUTPUT_TOKENS)
    seen = []

    def recording(base):
        def call(request):
            seen.append(request['body'])
            return base(request)
        return call

    wrapped = {p: recording(t) for p, t in transports.items()}
    shim = hm.ModelShim(plan, wrapped, keys=keys, min_interval=min_interval, sleep=sleep, ledger_dir=str(ledger_dir))
    started, stop = time.monotonic(), None
    spent0 = shim.spend.spent_inr
    world_dir = Path(workdir) / 'world'
    try:
        with hm.ShimServer(shim) as srv:
            env = {'PYTHONPATH': str(ROOT / 'src')}
            try:
                with pr.PiRpcSession(base_url=srv.base_url, model_id=model, workdir=str(Path(workdir) / 'w'), mcp_command=sys.executable,
                                     mcp_env=env, timeout=pi_timeout, api_key=srv.token,
                                     mcp_args=['-m', 'supplychainworld.world_mcp_v7', '--fixture', fixture_id, '--dir', str(world_dir)]) as s:
                    s.prompt(first_prompt(fixture))
            except pr.PiError as exc:
                # the NVIDIA trial terms bar keeping its text: an error body can echo a prompt, so only the error's class is kept for that route
                stop = 'pi_error: %s' % (type(exc).__name__ if provider == 'nvidia' else str(exc)[:200])
        accounting = shim.accounting()
    finally:
        shim.close()
    a = accounting[provider]                       # only the provider of this model: the other one is not in the plan and reads as stopped
    if a.get('stopped'):
        stop = stop or 'provider_stopped: %s' % a['stopped']
    limited = (a.get('model_stopped') or {}).get(model)
    if limited and 'HTTP 429' in str(limited) and not a.get('stopped'):
        stop = stop or 'provider_limited: %s' % limited          # the provider rate-limited the model: a limit, not a test of the model
    elif limited:
        stop = stop or 'provider_stopped: %s' % limited
    if a['requests'] > len(seen):                  # a request the guards refused before sending: the request cap or the INR cap
        stop = stop or 'not_sent: a request was refused before it left (request cap or INR cap)'
    if provider == 'sarvam' and budget is not None:
        budget.note_sarvam_requests(a['requests'])
    episode = world_dir / w.EPISODE
    graded = grade(fixture, episode, seen) if episode.exists() else None
    if graded is None:
        stop = stop or 'no_world_record'
    log = list(shim.request_log)                  # timings, statuses and token counts only (the shim never puts a prompt or a reply in it)
    if not (graded and graded.get('completed')) and not stop:
        last = log[-1] if log else None            # an episode that did not complete and has no stop reason: keep what is known about the last request
        stop = 'unexplained_incomplete: %d requests logged; last: %s' % (len(log), json.dumps({k: last.get(k) for k in ('status', 'finish_reason', 'cut', 'error', 'latency_ms')}) if last else 'none')
    return {'fixture_id': fixture_id, 'model': model, 'provider': provider, 'grade': graded, 'accounting': accounting,
            'request_log': log, 'sessions_dir': str(Path(workdir) / 'w' / 'sessions'),
            'inr_this_episode': round(accounting['sarvam']['inr_spent'] - spent0, 6) if provider == 'sarvam' else 0.0,
            'requests': len(seen), 'request_bytes': [len(b) for b in seen], 'stop': stop,
            'seconds': round(time.monotonic() - started, 1)}


def probe_facts(result):
    """The facts `harness_bare_check.probe_verdict` needs, read from an episode result (never from what the model says)."""
    g = result['grade'] or {}
    a = result['accounting'][result['provider']]
    stop = result['stop'] or ''
    return {'accepted_actions': g.get('valid_actions', 0), 'refused_by_shim': a.get('refused', 0) + (1 if stop.startswith('not_sent') else 0),
            'leaks': len(g.get('observation_leaks') or []), 'feasible': g.get('verifier_feasible'), 'replay': g.get('replay_reproduced'),
            'provider_stopped': stop.startswith('provider_stopped'), 'provider_limited': stop.startswith('provider_limited'), 'harness_error': stop.startswith('pi_error') or stop.startswith('no_world_record'),
            'completed': bool(g.get('completed')), 'cut_replies': a.get('cut_replies', 0), 'translated': a.get('translated', 0),
            'spent_inr': result['inr_this_episode']}


def row_for_decide(result, repeat):
    """One Pi episode as a row for `harness_bare_check.decide`. Losses are classed by cause: Pi or the world record missing is the
    harness; a provider stop is the provider; a request the guards refused is neither (it is the plan's own cap) and shows as not completed."""
    g = result['grade']
    stop = result['stop'] or ''
    scored = bool(g and g['completed'] and g['metrics'] and g['valid_actions'] > 0)
    return {'model': result['model'], 'fixture_id': result['fixture_id'], 'repeat': repeat, 'completed': bool(g and g['completed']),
            'scored': scored, 'feasible': g['verifier_feasible'] if g else None, 'replay': g['replay_reproduced'] if g else None,
            'leaks': len(g['observation_leaks']) if g else 0, 'invalid_actions': g['invalid_actions'] if g else 0,
            'metrics': g['metrics'] if scored else None, 'zero_quantity_accepted': g['scenario_change_counts']['zero_quantity_accepted'] if g else 0,
            'harness_loss': stop.startswith('pi_error') or stop.startswith('no_world_record'),
            'provider_loss': stop.startswith('provider_stopped') or stop.startswith('provider_limited'),
            'provider_limited': stop.startswith('provider_limited')}
