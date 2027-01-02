"""The v1 comparison plan as data: three arms (basic, one-step only, full v1), their cases and models, the queue, the caps, the spend and the decision rules.

Pure code: no model call, no key, no network. A plan is a pre-registration: it is committed on its own, before any model call, and a run needs the
owner's go for its exact hash (`harness_bare_gate`). Two kinds: `trial` (a few games to MEASURE the cost and request pattern of every arm; descriptive only,
no verdict, a stop of its own) and `full` (the three-arm test with the decision rules below). The old plans, gate and driver are not touched: this plan is
shaped so the same launch checks, claim, ledger, resume and stops accept it. Every business number and threshold is PROVISIONAL, needs practitioner value."""
import hashlib
import json
from pathlib import Path

from . import harness_bare_check as bc
from . import harness_bare_gate as gate
from . import harness_sarvam_total as sat
from . import sarvam_prices_advisor as sap
from . import v1_cases as vc
from . import v1_play as vp

SCHEMA = 'v1-plan-1'
ROOT = Path(__file__).resolve().parents[2]
ARMS = ('basic', 'onestep', 'full')
ARM_PROFILES = {'basic': 'pi_bare_v9', 'onestep': 'onestep_v9', 'full': 'full_v5_v9'}
ARM_LABELS = {'basic': 'basic Pi harness', 'onestep': 'one-move-only (the lock, nothing else)', 'full': 'full v1 (plan, preview, skills, sums, adviser)'}
EPISODE_TIMEOUT_S = 1200
ADVISOR_MODEL, ADVISOR_ALLOWANCE = 'glm5.3', 3
PROBE_FIXTURE = 's09-sudden-5d'
FULL_CASES = ('s09-warned-delayed-10d', 's09-multitier-cancel-10d', 's09-alt-cheaper-winnable-10d')      # only two of the five public cases leave room (no-model search)
MODELS = {'glm5.3-flash': {'id': 'glm5.3-flash', 'provider': 'sarvam', 'label': 'GLM 5.3 flash'},
          'nvidia/nemotron-3-ultra-550b-a55b:free': {'id': 'nvidia/nemotron-3-ultra-550b-a55b:free', 'provider': 'openrouter', 'label': 'Nemotron 3 Ultra (OpenRouter free route)'}}
# PROVISIONAL guesses of INR per episode on glm5.3-flash, replaced by the trial's measurements before the full test is costed
# (trial 1, run 7a0e4844590b, measured the 5-day figures: basic 1.36, one-step 1.36, full 3.32; the 10-day figures are those scaled by the longer game and are still guesses,
# and the adviser was refused in that trial so its price is unmeasured)
GUESS_INR = {'basic': {5: 1.4, 10: 3.0}, 'onestep': {5: 1.4, 10: 3.3}, 'full': {5: 3.4, 10: 8.0}}
TRIAL_STEPS = (('basic', 's09-sudden-5d'), ('onestep', 's09-sudden-5d'), ('full', 's09-sudden-5d'), ('full', 's09-warned-delayed-10d'))
TRIAL_STOP_INR = 40.0              # the owner was told about INR 40: the run stops there and reports
# a second small trial, to measure what the first could not: the adviser answering live, and ten-day games of every arm that finish
TRIAL2_STEPS = (('basic', 's09-warned-delayed-10d'), ('onestep', 's09-warned-delayed-10d'), ('full', 's09-warned-delayed-10d'), ('full', 's09-alt-cheaper-winnable-10d'))
TRIAL2_STOP_INR = 60.0             # PROVISIONAL: the owner has not approved this trial; the figure is what a stop would be if they do
TRIALS = {'trial': {'steps': TRIAL_STEPS, 'stop': TRIAL_STOP_INR, 'fixtures': ('s09-sudden-5d', 's09-warned-delayed-10d')},
          'trial2': {'steps': TRIAL2_STEPS, 'stop': TRIAL2_STOP_INR, 'fixtures': ('s09-warned-delayed-10d', 's09-alt-cheaper-winnable-10d')}}
FULL_REPEATS = 8

# the decision rules, fixed before any result (spec and docs/harness-v1-comparison-plan.md). Thresholds are PROVISIONAL.
ANALYSIS = {
    'unit': 'the paired difference per (model, case, repeat), interval from a paired bootstrap resampling episodes inside each model, fixed seed',
    'main_comparison': {'arm': 'full', 'against': 'basic', 'metric': 'otif_orders_met'},
    'order': [{'arm': 'full', 'against': 'basic'}, {'arm': 'full', 'against': 'onestep'}],
    'order_rule': 'fixed sequence: the second comparison is tested only if the first passes; basic against onestep is shown, never a claim',
    'delivery_gate': {'metric': 'otif_orders_met', 'min_gain': 0.20, 'rule': 'pass if the mean difference is at least min_gain and the 95 percent interval excludes zero; '
                      '"ruled out" if the top of the interval is below min_gain; otherwise inconclusive'},
    'guardrails': {'units_on_time_share': {'fails_if': 'top of the interval below 0', 'note': 'PROVISIONAL; a margin of -0.05 would pass only about 17 percent of the time at a true difference of zero with 48 pairs'},
                   'net_cost': {'fails_if': 'bottom of the interval above 0 (clearly dearer), in USD per game', 'note': 'PROVISIONAL, needs practitioner value'}},
    'reported_side_by_side': ['otif_orders_met', 'units_on_time_share', 'net_cost'],
    'no_blended_score': True,
    'bootstrap': {'resamples': 10000, 'seed': 20270101, 'ci_level': 0.95},
    'unscored_rule': 'an episode that ran but was not scored counts as zero orders met in its own arm; one lost to the provider is dropped, as in the benchmark',
}


def world(fixtures):
    fx = {f: vc.fixture_by_id(f) for f in fixtures}
    return {'name': 'S01 v0.9 (v1 comparison)', 'fixtures': list(fixtures), 'probe_fixture': PROBE_FIXTURE if PROBE_FIXTURE in fixtures else fixtures[0],
            'horizon_days': {f: fx[f]['horizon_days'] for f in fixtures}, 'units_required': {f: sum(o['quantity'] for o in fx[f]['scenario']['orders']) for f in fixtures}}


def request_cap(world_, fixture_id):
    return bc.REQUESTS_PER_DAY * world_['horizon_days'][fixture_id]


def full_queue(world_, models, repeats):
    """Per model: the probe (the basic arm on the probe fixture, repeat 0), then repeat by repeat, case by case, the three arms in an order that rotates with the
    repeat, so a time-of-day or rate-limit effect is not one arm's."""
    queue = []
    for m in models:
        queue.append({'kind': 'probe', 'model': m['id'], 'provider': m['provider'], 'fixture_id': world_['probe_fixture'], 'repeat': 0, 'arm': 'basic'})
        for r in range(1, repeats + 1):
            order = ARMS[(r - 1) % 3:] + ARMS[:(r - 1) % 3]
            for f in world_['fixtures']:
                for a in order:
                    queue.append({'kind': 'episode', 'model': m['id'], 'provider': m['provider'], 'fixture_id': f, 'repeat': r, 'arm': a})
    return queue


def trial_queue(model, kind='trial'):
    steps = list(TRIALS[kind]['steps'])
    queue = [{'kind': 'probe', 'model': model['id'], 'provider': model['provider'], 'fixture_id': steps[0][1], 'repeat': 0, 'arm': steps[0][0]}]
    queue += [{'kind': 'episode', 'model': model['id'], 'provider': model['provider'], 'fixture_id': f, 'repeat': 1, 'arm': a} for a, f in steps[1:]]
    return queue


def shim_cap(world_, arm, fixture_id):
    return request_cap(world_, fixture_id) + (ADVISOR_ALLOWANCE if arm == 'full' else 0)


def estimate(queue, world_, inr_table=None):
    """Expected Sarvam INR per model from a table of INR per episode by arm and horizon (PROVISIONAL guesses until the trial measures them)."""
    table = inr_table or GUESS_INR
    per, total = {}, 0.0
    for m in sorted({(s['model'], s['provider']) for s in queue}):
        mine = [s for s in queue if s['model'] == m[0]]
        # the adviser is billed on Sarvam for every model, whatever route the model itself is on (about INR 1.4 a call is a PROVISIONAL guess: no adviser call has been answered yet)
        cost = [(s, (table[s['arm']][world_['horizon_days'][s['fixture_id']]] if m[1] == 'sarvam' else 0.0) + (ADVISOR_ALLOWANCE * 1.4 if s['arm'] == 'full' else 0.0)) for s in mine]
        probe = sum(c for s, c in cost if s['kind'] == 'probe')
        rest = sum(c for s, c in cost if s['kind'] != 'probe')
        per[m[0]] = {'inr_probe_est': round(probe, 2), 'inr_full_set_est': round(rest, 2)}
        total += probe + rest
    return {'per_model': per, 'expected_sarvam_inr': round(total, 2), 'range_sarvam_inr': [round(total * 0.6, 2), round(total * 2.0, 2)],
            'basis': 'PROVISIONAL guesses per episode (GUESS_INR); the trial replaces them with measured rupees, requests and input size per arm'}


def file_hashes(paths):
    return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sorted(paths)}


def v1_bound_files():
    paths = [str(p.relative_to(ROOT)) for p in sorted((ROOT / 'src' / 'supplychainworld').glob('v1_*.py'))]
    paths += [str(p.relative_to(ROOT)) for p in sorted((ROOT / 'scripts').glob('v1_*.py'))]
    paths += ['src/supplychainworld/world_mcp_proposer.py', 'src/supplychainworld/pi_proposer_session.py', 'src/supplychainworld/v1_world_server.py',
              'harbor_tasks/pi-s01-v1/run_v1_episode.py', 'harness/pi/manager/decisions_s01_v2.json']
    paths += [str(p.relative_to(ROOT)) for p in sorted((ROOT / 'harness' / 'pi' / 'manager').rglob('*')) if p.is_file() and p.name != '.DS_Store']
    return sorted(set(paths))


def bound_ok(plan):
    """Every file the v1 arms use still hashes to what the plan recorded."""
    try:
        return all(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() == h for f, h in (plan.get('bound') or {}).get('v1_files_sha256', {}).items()) and bool(plan['bound']['v1_files_sha256'])
    except (OSError, KeyError, TypeError):
        return False


def config_hashes():
    return {a: hashlib.sha256(json.dumps({'arm': a, 'profile': ARM_PROFILES[a], 'options': vp.PROFILES.get(ARM_PROFILES[a]), 'model_request_cap': 'REQUESTS_PER_DAY x days',
                                          'reply_limit': 16384, 'adviser_allowance': ADVISOR_ALLOWANCE if a == 'full' else 0}, sort_keys=True).encode()).hexdigest() for a in ARMS}


def build_plan(kind, *, ledger_total_at_plan_inr, inr_table=None, repeats=FULL_REPEATS, model_ids=None):
    if kind not in ('trial', 'trial2', 'full'):
        raise ValueError("kind is 'trial', 'trial2' or 'full'")
    is_trial = kind in TRIALS
    stop_inr = TRIALS[kind]['stop'] if is_trial else None
    models = [MODELS[i] for i in (model_ids or (('glm5.3-flash',) if is_trial else ('glm5.3-flash', 'nvidia/nemotron-3-ultra-550b-a55b:free')))]
    fixtures = TRIALS[kind]['fixtures'] if is_trial else FULL_CASES
    w = world(fixtures)
    queue = trial_queue(models[0], kind) if is_trial else full_queue(w, models, repeats)
    est = estimate(queue, w, inr_table)
    allowance = bc.allowance_for(ledger_total_at_plan_inr)
    plan = {
        'schema': SCHEMA, 'kind': kind, 'route': 'harbor',
        'status': 'PLAN. Commit this file on its own, before any model call. Merging does not start a run: a run needs the owner\'s go for this exact plan hash.',
        'review_status': 'owner review only, not independent practitioner review; every business number and threshold is PROVISIONAL, needs practitioner value',
        'purpose': ('Measure the cost, requests and input size of each arm (descriptive only, no verdict).' if is_trial else
                    'Does full v1 deliver more than the basic harness on orders met on time, with units on time and net cost as guardrails?') + ' No claim about model ability or training value.',
        'world': w, 'models': models, 'arms': {a: {'label': ARM_LABELS[a], 'profile': ARM_PROFILES[a], 'config_sha256': config_hashes()[a]} for a in ARMS},
        'arm_order': list(ARMS), 'repeats': 1 if is_trial else repeats, 'episode_timeout_s': EPISODE_TIMEOUT_S,
        'limits_equal_across_arms': {'model_requests_per_episode': {f: request_cap(w, f) for f in fixtures}, 'reply_limit_tokens': 16384, 'stop_at_game_end': True,
                                     'logs_saved': True, 'episode_timeout_s': EPISODE_TIMEOUT_S,
                                     'adviser': 'a separate role on the Sarvam route, at most %d requests, its own shim room (full arm only), counted and priced' % ADVISOR_ALLOWANCE},
        'per_episode_shim_cap': {a: {f: shim_cap(w, a, f) for f in fixtures} for a in ARMS},
        'probe_fixture': w['probe_fixture'], 'queue_length': len(queue), 'queue': queue,
        'analysis': ANALYSIS if kind == 'full' else {'descriptive_only': True, 'reported_per_arm': ['episodes', 'completed', 'requests', 'input_chars', 'output_tokens', 'inr', 'advisor_asked', 'advisor_answered', 'advisor_inr',
                                                                                                      'otif_orders_met', 'units_on_time_share', 'net_cost', 'stop_reasons']},
        'stops': {'provider_request_cap': sum(shim_cap(w, s['arm'], s['fixture_id']) for s in queue), 'breaker': bc.BREAKER, 'harness_loss_limit': bc.HARNESS_LOSS_LIMIT,
                  'run_stop_inr': stop_inr,
                  'run_stop_rule': ('the run stops and reports when its own spend reaches run_stop_inr (INR %.0f)' % stop_inr) if is_trial else 'the run pauses at 1.5 x the estimate',
                  'integrity': 'the first scored episode the checker finds infeasible, not replayable or leaking stops the whole run'},
        'spend': {'currency': 'INR', 'rule': 'the INR 10000 total across all runs, committed ledger config/sarvam_total_ledger.jsonl', 'expected_sarvam_inr': est['expected_sarvam_inr'],
                  'allowance_inr': allowance, 'ledger_total_at_plan_inr': ledger_total_at_plan_inr, 'openrouter': 'free-tier models only, USD 0 ceiling',
                  'advisor': 'glm5.3 on Sarvam (full arm only), priced from its own table, counted in the same ledger'},
        'advisor': {'model': ADVISOR_MODEL, 'provider': 'sarvam', 'price_table_sha256': sap.price_table_hash(), 'allowance_per_episode': ADVISOR_ALLOWANCE},
        'estimate': est,
        'inputs': {'eval19_5_reference_sha256': hashlib.sha256((gate.CHECK / 'eval19_5_reference.json').read_bytes()).hexdigest(),
                   'dry_run_sha256': hashlib.sha256((gate.CHECK / 'dry_run.json').read_bytes()).hexdigest()},
        'bound': {'rule_files_sha256': file_hashes(gate.BOUND_FILES), 'price_table_sha256': sat.price_table_hash(), 'v1_files_sha256': file_hashes(v1_bound_files())},
    }
    plan['plan_sha256'] = bc.plan_hash(plan)
    return plan
