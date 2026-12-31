"""The final S01 benchmark: plain Pi against the full harness, the same models, fixtures and repeats, paired cell by cell (issue #150).

Question, fixed before any result exists: across all six models together, does `full_v3` beat `pi_bare` on OTIF orders met? Everything else is
secondary and shown, not declared. This file holds the rules (pure: no model call, no network, no key): the queue, the plan, the pooled analysis with its
interval, the one-time extension rule and `BenchmarkRun`, which reuses the committed pilot driver (claim, push after every episode, resume, stops).

The pooled estimate is the mean over models of each model's mean paired difference (full minus bare, same fixture and repeat), so every model counts
equally. Its interval is a 95 percent percentile bootstrap that resamples pairs within each model, with a fixed seed, so the same rows always give the same
interval. "Beats" means the whole interval is above zero; below zero, plain Pi is better; otherwise the result is "not shown". Too few models or too many
unscored pairs give "inconclusive", never a verdict.

The extension rule (one extension, from 3 to 5 repeats, for every model and both profiles) looks only at the spread of the paired differences inside each
model, never at their mean or sign: extend if the smallest pooled difference the data could see, 2.8 standard errors, is bigger than `delta`, the smallest
OTIF difference the owner says is worth acting on. `delta` is the owner's number and a plan cannot be built without it.

Nothing here claims anything about model ability or about training value. All business numbers are PROVISIONAL, needs practitioner value.
"""
import json
import math
import random

from . import harness_bare_check as bc
from . import harness_bare_run as hbr
from . import harness_pilot as hp

SCHEMA = 'harness-benchmark-plan-1'
BASELINE, CANDIDATE = 'pi_bare', 'full_v3'     # the one final full profile: manager, start plan, skills, four hooks, calculators, what-if, advisor on request
PROFILE_ORDER = (BASELINE, CANDIDATE)
EPISODE_TIMEOUT_S = 1200                 # Pi's whole-episode limit, the same for every model and both profiles (it was 300; Qwen4's steps take up to 28 s)
REPEATS, EXTENDED_REPEATS = 3, 5
PRIMARY_METRIC, PRIMARY_BETTER = 'otif_orders_met', 'higher'
SECONDARY_METRICS = (('net_cost', 'lower'), ('unit_days_late', 'lower'))
BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, CI_LEVEL = 10000, 20261231, 0.95
DETECTABLE_SE_MULTIPLE = 2.8             # 80 percent power at a 5 percent two-sided level
MIN_MODELS_FOR_VERDICT, MIN_PAIRS_PER_MODEL, MAX_DROPPED_FRACTION = 4, 10, 0.20

# run order: the free models first (no money), then the Sarvam models, cheapest first, Gemma 4 last. The checkpoint reads the first Sarvam model.
MODELS = (
    {'id': 'nvidia/nemotron-3-ultra-550b-a55b:free', 'provider': 'openrouter', 'label': 'Nemotron 3 Ultra (OpenRouter free route)'},
    {'id': 'qwen/qwen4-35b-a3b', 'provider': 'nvidia', 'label': 'Qwen4 35B-A3B (NVIDIA trial route, results internal only)'},
    {'id': 'glm5.3-flash', 'provider': 'sarvam', 'label': 'GLM 5.3 flash'},
    {'id': 'sarvam-105b', 'provider': 'sarvam', 'label': 'Sarvam 105B'},
    {'id': 'deepseekv4.1-flash-1214', 'provider': 'sarvam', 'label': 'DeepSeek V4.1 flash 1214'},
    {'id': 'gemma4', 'provider': 'sarvam', 'label': 'Gemma 4 31B'},
)
# measured INR per plain-Pi episode in committed runs (GST included); Gemma 4 is NOT measured: its probe cost INR 7.97 in 21 requests, so a 10-day episode is a guess
BARE_INR_PER_EPISODE = {'glm5.3-flash': 2.5, 'sarvam-105b': 2.75, 'deepseekv4.1-flash-1214': 3.19, 'gemma4': 15.0}
GEMMA_INR_RANGE = (10.0, 25.0)
PROBE_INR = {'glm5.3-flash': 1.9, 'sarvam-105b': 2.1, 'deepseekv4.1-flash-1214': 2.5, 'gemma4': 8.0}
FULL_COST_FACTOR = 1.5                   # ASSUMPTION from 2 pilot cells per arm (1.3 to 1.5)
INTRO_MODELS = ('sarvam-105b', 'deepseekv4.1-flash-1214')      # Sarvam lists these at introductory prices "through the end of 2026"; the 2027 prices are unpublished
ASSUMED_PRICE_FACTOR = 2.0                  # the owner's rule (2026-12-31 18:42 UTC, "Start, budget for double prices"): count these two at DOUBLE until Sarvam publishes
ADVISOR_CALLS_PER_EPISODE = 3                # the advisor's cap per episode (harness_advisor)
ADVISOR_INR_PER_FULL_EPISODE = (1.4, 4.2)   # glm5.3 on Sarvam for all six models: INR 1.4 a call from its own price table, at least one call to at most 3 (harness thread); PROVISIONAL until measured on v0.9


class BenchmarkError(ValueError):
    pass


def world_ok(world):
    """A world is {'name', 'fixtures': [ids], 'probe_fixture', 'horizon_days': {id: days}}."""
    try:
        ids = list(world['fixtures'])
        return (bool(world['name']) and len(ids) == len(set(ids)) and ids and world['probe_fixture'] in ids
                and all(isinstance(world['horizon_days'][f], int) and world['horizon_days'][f] > 0 for f in ids))
    except (KeyError, TypeError):
        return False


def build_queue(world, models=MODELS, repeats=REPEATS, first_repeat=1, probe=True):
    """Per model: the probe (plain Pi on the probe fixture, repeat 0), then repeat by repeat, fixture by fixture, both profiles in PROFILE_ORDER. A stop
    leaves comparable pairs. `first_repeat`/`probe=False` give the extension (repeats 4 and 5) with the same order."""
    if not world_ok(world):
        raise BenchmarkError('not a usable world description')
    queue = []
    for m in models:
        if probe:
            queue.append({'kind': 'probe', 'model': m['id'], 'provider': m['provider'], 'fixture_id': world['probe_fixture'], 'repeat': 0, 'arm': BASELINE})
        for r in range(first_repeat, repeats + 1):
            order = PROFILE_ORDER if r % 2 == 1 else tuple(reversed(PROFILE_ORDER))      # counterbalanced: a time-of-day or rate-limit effect is not one profile's
            for f in world['fixtures']:
                for p in order:
                    queue.append({'kind': 'episode', 'model': m['id'], 'provider': m['provider'], 'fixture_id': f, 'repeat': r, 'arm': p})
    return queue


def step_arm(step):
    """The profile a step runs under. Every queued step carries one; the base driver builds ONE step without it, the translated retry of a probe, and a probe is
    always plain Pi. So: a probe without an arm is plain Pi; an episode without a valid arm is an error, never a guess."""
    if not isinstance(step, dict):
        raise ValueError('a step is a dict')
    arm = step.get('arm')
    if arm in PROFILE_ORDER:
        return arm
    if arm is None and step.get('kind') == 'probe':
        return BASELINE
    raise ValueError('step has no valid arm: %r' % (arm,))


def episode_request_cap(world, fixture_id, profile):
    """The most requests one episode may make: the managed rate for the full profile, the bare rate for plain Pi (the same caps the pilot used)."""
    days = world['horizon_days'][fixture_id]
    if profile == BASELINE:
        return bc.REQUESTS_PER_DAY * days
    return hp.MANAGED_REQUESTS_PER_DAY * days + hp.PLAN_EXTRA_REQUESTS + ADVISOR_CALLS_PER_EPISODE


def estimate(world, models=MODELS, repeats=REPEATS):
    """Expected Sarvam INR, from measured plain-Pi costs, the stated factor and the stated advisor cost. An ESTIMATE; the run pauses at 1.5 times it."""
    cells = len(world['fixtures']) * repeats
    per, central, low, high = {}, 0.0, 0.0, 0.0
    lo_a, hi_a = ADVISOR_INR_PER_FULL_EPISODE
    mid_a = (lo_a + hi_a) / 2
    for m in models:
        row = {'cells_per_profile': cells, 'inr_probe_est': 0.0, 'inr_episodes_est': 0.0, 'inr_advisor_est': round(cells * mid_a, 2)}
        if m['provider'] == 'sarvam':
            f = ASSUMED_PRICE_FACTOR if m['id'] in INTRO_MODELS else 1.0      # ASSUMED 2027 price for the introductory models
            c = BARE_INR_PER_EPISODE[m['id']] * f
            probe = PROBE_INR[m['id']] * f
            row['inr_probe_est'] = round(probe, 2)
            row['inr_episodes_est'] = round(cells * c * (1 + FULL_COST_FACTOR), 2)
            lo_c, hi_c = (GEMMA_INR_RANGE if m['id'] == 'gemma4' else (c, c))
            low += probe + cells * lo_c * (1 + FULL_COST_FACTOR)
            high += probe + cells * hi_c * (1 + FULL_COST_FACTOR)
        row['inr_full_set_est'] = round(row['inr_episodes_est'] + row['inr_advisor_est'], 2)     # the key the driver's checkpoint reads
        central += row['inr_probe_est'] + row['inr_episodes_est'] + row['inr_advisor_est']
        low += cells * lo_a
        high += cells * hi_a
        per[m['id']] = row
    episodes = 2 * cells * len(models) + len(models)      # plus one probe episode per model; retries after a rate limit and reruns are not included
    run_h = lambda model_s: round(episodes * (HARBOR_SECONDS_PER_EPISODE + model_s) / 3600.0, 1)
    return {'per_model': per, 'expected_sarvam_inr': round(central, 2),
            'running_time_hours': {'episodes': episodes, 'harbor_overhead': run_h(0), 'central': run_h(MODEL_SECONDS_PER_EPISODE[1]),
                                   'low': run_h(MODEL_SECONDS_PER_EPISODE[0]), 'high': run_h(MODEL_SECONDS_PER_EPISODE[2]),
                                   'worst_case_every_episode_hits_the_limit': run_h(EPISODE_TIMEOUT_S),
                                   'note': 'ESTIMATE, one run at a time: Harbor adds about %d s per episode (measured with stand-ins); the model time of %d to %d s an episode is a guess, not measured on v0.9; free models add rate-limit waits. Includes one probe a model; excludes the extension, reruns and rate-limit retries.' % (HARBOR_SECONDS_PER_EPISODE, MODEL_SECONDS_PER_EPISODE[0], MODEL_SECONDS_PER_EPISODE[2])},
            'range_sarvam_inr': [round(low, 2), round(high, 2)],
            'basis': 'plain-Pi INR per episode measured in committed runs (Gemma 4 not measured: a guess of INR %.0f to %.0f; sarvam-105b and DeepSeek 1214 at an ASSUMED %.0fx their introductory price); full profile assumed %.1fx; the advisor '
                     '(glm5.3 on Sarvam for all six models, not yet built) assumed INR %.0f to %.0f per full-profile episode. PROVISIONAL, needs a measured value.'
                     % (GEMMA_INR_RANGE[0], GEMMA_INR_RANGE[1], ASSUMED_PRICE_FACTOR, FULL_COST_FACTOR, lo_a, hi_a)}


def build_plan(*, world, delta_otif, ledger_total_at_plan_inr, rule_files_sha256, price_table_sha256, bench_files_sha256, configs, extra_inputs=None,
               models=MODELS, repeats=REPEATS, advisor=None, assumed_prices=None):
    """The machine-readable benchmark plan. `delta_otif` is the owner's smallest OTIF difference worth acting on: no number, no plan."""
    if isinstance(delta_otif, bool) or not isinstance(delta_otif, (int, float)) or not math.isfinite(delta_otif) or delta_otif <= 0:
        raise BenchmarkError('the owner must set delta_otif, a positive number, before a plan can be built')
    est = estimate(world, models, repeats)
    queue = build_queue(world, models, repeats)
    extension = build_queue(world, models, EXTENDED_REPEATS, first_repeat=repeats + 1, probe=False)
    est5 = estimate(world, models, EXTENDED_REPEATS)
    est['extension_extra_inr'] = {'central': round(est5['expected_sarvam_inr'] - est['expected_sarvam_inr'], 2),
                                  'range': [round(est5['range_sarvam_inr'][0] - est['range_sarvam_inr'][0], 2), round(est5['range_sarvam_inr'][1] - est['range_sarvam_inr'][1], 2)],
                                  'note': 'extra spend of repeats 4 and 5 if the owner says yes; NOT in expected_sarvam_inr'}
    sarvam = {m['id'] for m in models if m['provider'] == 'sarvam'}
    worst_requests = sum(episode_request_cap(world, s['fixture_id'], s['arm']) if s['model'] in sarvam else (ADVISOR_CALLS_PER_EPISODE if s['arm'] != BASELINE else 0)
                         for s in queue + extension)      # a free model's full-profile episode still sends up to 3 advisor requests to Sarvam
    allowance = bc.allowance_for(ledger_total_at_plan_inr)
    plan = {
        'schema': SCHEMA,
        'assumed_prices': assumed_prices,    # {status: ASSUMED, prices, sha256, rule}: counted in the ledger by the shim, never presented as published
        'advisor': advisor,       # {'model', 'provider', 'price_table_sha256', 'price_table_file', ...}: stated by the plan script, which may read the advisor's price table
        'route': 'harbor',        # the ONLY route a live run accepts: every episode in a sealed Harbor container; the host route exists only for loopback stand-in tests
        'status': 'PLAN. Commit this file on its own, after the world, the profiles and the container are settled and before any model call. Merging does not start a run.',
        'review_status': 'owner review only, not independent practitioner review; every business number is PROVISIONAL, needs practitioner value',
        'purpose': 'Across all models together, does the full harness beat plain Pi on OTIF orders met, on the finished supplier-delay scenario? '
                   'No claim about model ability or training value.',
        'world': dict(world), 'models': [dict(m) for m in models],
        'profiles': {p: {'config_sha256': configs.get(p)} for p in PROFILE_ORDER}, 'profile_order': list(PROFILE_ORDER),
        'repeats': repeats, 'cells_per_model_per_profile': len(world['fixtures']) * repeats,
        'episode_timeout_s': EPISODE_TIMEOUT_S,
        'timeout_rule': 'one limit for every model and both profiles; an episode that reaches it is recorded as timed out (incomplete) and is never dropped',
        'probe_fixture': world['probe_fixture'], 'queue_length': len(queue), 'queue': queue,
        'extension': {'to_repeats': EXTENDED_REPEATS, 'queue': extension, 'delta_otif': delta_otif, 'rule': EXTENSION_RULE,
                      'once': 'one extension at most; for every model and both profiles; no other repeats, no dropped cells, no changed outcome'},
        'per_episode_request_cap': {p: {f: episode_request_cap(world, f, p) for f in world['fixtures']} for p in PROFILE_ORDER},
        'analysis': {'primary': {'metric': PRIMARY_METRIC, 'better': PRIMARY_BETTER, 'estimate': ANALYSIS_ESTIMATE, 'interval': ANALYSIS_INTERVAL,
                                 'verdicts': ANALYSIS_VERDICTS, 'bootstrap_resamples': BOOTSTRAP_RESAMPLES, 'seed': BOOTSTRAP_SEED, 'ci_level': CI_LEVEL,
                                 'min_models': MIN_MODELS_FOR_VERDICT, 'min_pairs_per_model': MIN_PAIRS_PER_MODEL, 'max_dropped_fraction': MAX_DROPPED_FRACTION},
                     'secondary': [m for m, _ in SECONDARY_METRICS] + ['completion', 'invalid_actions', 'timed_out', 'requests', 'inr', 'per_model_differences'],
                     'secondary_note': 'shown beside the primary result, never used to call a win; per-model differences see only large effects with 3 repeats'},
        'stops': {'provider_request_cap': worst_requests, 'provider_request_cap_note': 'a runaway guard sized to the worst case of every Sarvam step of the plan and its extension; the shim also caps each episode', 'breaker': bc.BREAKER, 'episode_stops': list(bc.EPISODE_STOPS),
                  'checkpoint': 'after the first Sarvam model finishes, if its spend is above %.1f x its estimate the run pauses and the owner decides' % bc.CHECKPOINT_FACTOR,
                  'integrity': 'the first scored episode the checker finds infeasible, not replayable or leaking stops the whole run',
                  'harness_loss_limit': bc.HARNESS_LOSS_LIMIT},
        'spend': {'currency': 'INR', 'rule': 'the INR 10000 total across all runs, committed ledger config/sarvam_total_ledger.jsonl',
                  'expected_sarvam_inr': est['expected_sarvam_inr'], 'allowance_inr': allowance, 'ledger_total_at_plan_inr': ledger_total_at_plan_inr,
                  'run_cap': 'no limit of the run\'s own (the owner removed run and episode limits on 2026-12-31): the run may spend until the committed ledger holds '
                             'INR 10000, the total across all runs; allowance_inr is what was left of it when the plan was made. The run pauses if the first Sarvam '
                             'model costs over 1.5 x its estimate.',
                  'openrouter': 'free-tier models only, USD 0 ceiling, through the existing adapter',
                  'nvidia': 'trial key, internal use only: results from this route are not distributed (trial terms 4.2) and no sealed data is sent (3.3)',
                  'advisor': 'glm5.3 on Sarvam for every model, free ones included: the free models\' own calls cost nothing, their advice calls are Sarvam spend'},
        'estimate': est, 'inputs': dict(extra_inputs or {}),
        'bound': {'rule_files_sha256': dict(rule_files_sha256), 'price_table_sha256': price_table_sha256, 'benchmark_files_sha256': dict(bench_files_sha256)},
    }
    plan['plan_sha256'] = bc.plan_hash(plan)
    return plan


EXTENSION_RULE = ('after every repeat 1 to 3 cell is in, compute s, the SD of the paired differences inside each model (so the effect and its sign drop out), pooled '
                  'over models; extend once to 5 repeats iff 2.8 x SE(pooled mean) > delta_otif, where SE uses s and the number of pairs per model only')
ANALYSIS_ESTIMATE = 'mean over models of each model\'s mean paired difference (full_v3 minus pi_bare, same fixture and repeat); every model counts equally'
ANALYSIS_INTERVAL = '95 percent percentile bootstrap, pairs resampled within each model, fixed seed'
ANALYSIS_VERDICTS = {'full_better': 'whole interval above zero', 'bare_better': 'whole interval below zero', 'not_shown': 'interval contains zero',
                     'inconclusive': 'fewer than %d models with %d paired cells, or over %d percent of cells unscored in a profile' % (
                         MIN_MODELS_FOR_VERDICT, MIN_PAIRS_PER_MODEL, int(MAX_DROPPED_FRACTION * 100))}


# ---- the analysis: pure functions of the committed rows
def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _valid_row(r):
    return (isinstance(r, dict) and r.get('kind') == 'episode' and isinstance(r.get('row'), dict) and r.get('arm') in PROFILE_ORDER
            and isinstance(r.get('model'), str) and isinstance(r.get('fixture_id'), str)
            and isinstance(r.get('repeat'), int) and not isinstance(r.get('repeat'), bool))


def episode_rows(rows):
    return [r for r in rows if _valid_row(r)]


def malformed_rows(rows):
    """Episode rows that cannot be placed in a cell (a field missing or of the wrong type): counted and shown, never silently used."""
    return sum(1 for r in rows if isinstance(r, dict) and r.get('kind') == 'episode' and not _valid_row(r))


def _metrics(r):
    """The metrics dict of a scored row, or {} for anything else (a malformed record never raises)."""
    row = r.get('row') if isinstance(r, dict) else None
    if not isinstance(row, dict) or not row.get('scored'):
        return {}
    m = row.get('metrics')
    return m if isinstance(m, dict) else {}


def _cells(rows):
    """(model, fixture, repeat) -> {profile: row}. The first row of a profile in a cell is the one that counts; a second one is counted by `duplicate_rows`."""
    cells = {}
    for r in episode_rows(rows):
        cells.setdefault((r['model'], r['fixture_id'], r['repeat']), {}).setdefault(r['arm'], r)
    return cells


def duplicate_rows(rows):
    seen, dup = set(), 0
    for r in episode_rows(rows):
        k = (r['model'], r['fixture_id'], r['repeat'], r['arm'])
        dup += k in seen
        seen.add(k)
    return dup


def _metric(r, metric, itt=True):
    """The metric of one episode. Pre-registered rule: an episode that ran but was not scored (it timed out, did not finish, or the harness lost it) counts as
    ZERO orders met, for either profile, because the orders were not met; an episode lost to the provider (its outage or rate limit) is not the profile's
    and is dropped. `itt=False` is the complete-case view (only scored episodes), shown beside the primary result."""
    m = _metrics(r)
    v = m.get(metric)
    if _num(v):
        return v
    row = r.get('row') or {}
    if itt and metric == PRIMARY_METRIC and not row.get('scored') and not row.get('provider_loss') and not row.get('provider_limited'):
        return 0.0
    return None


def paired_differences(rows, metric=PRIMARY_METRIC, itt=True):
    """model -> sorted list of ((fixture, repeat), full minus bare) for cells where both profiles have a value (see `_metric`)."""
    out = {}
    for (model, f, rep), by in sorted(_cells(rows).items()):
        if BASELINE in by and CANDIDATE in by:
            a, b = _metric(by[CANDIDATE], metric, itt), _metric(by[BASELINE], metric, itt)
            if a is not None and b is not None:
                out.setdefault(model, []).append(((f, rep), a - b))
    return out


def dropped_pairs(rows):
    """Cells present in either profile that are not a pair: counts overall and per profile (the profile that lacks a value), and how many episodes were
    counted as zero under the pre-registered rule, so a reader sees how much of the result rests on lost episodes."""
    total, lacking, zeroed = 0, {p: 0 for p in PROFILE_ORDER}, {p: 0 for p in PROFILE_ORDER}
    for by in _cells(rows).values():
        total += 1
        for p in PROFILE_ORDER:
            if p not in by or _metric(by[p], PRIMARY_METRIC) is None:
                lacking[p] += 1
            elif not _metrics(by[p]):
                zeroed[p] += 1
    paired = sum(len(v) for v in paired_differences(rows).values())
    return {'cells': total, 'paired': paired, 'dropped': total - paired, 'unscored_in_profile': lacking, 'counted_as_zero': zeroed,
            'duplicate_rows': duplicate_rows(rows), 'malformed_rows': malformed_rows(rows)}


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _sd(xs):
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def pooled_estimate(diffs_by_model):
    means = [_mean(v) for _, v in sorted(diffs_by_model.items()) if v]
    return _mean(means) if means else None


def bootstrap_interval(diffs_by_model, resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED, level=CI_LEVEL):
    """Percentile interval of the pooled estimate, pairs resampled with replacement within each model. Same input, same seed, same interval."""
    groups = [list(v) for _, v in sorted(diffs_by_model.items()) if v]
    if not groups:
        return None
    rng = random.Random(seed)
    est = []
    for _ in range(resamples):
        means = []
        for g in groups:
            n = len(g)
            means.append(sum(g[rng.randrange(n)] for _ in range(n)) / n)
        est.append(sum(means) / len(means))
    est.sort()
    lo_i = int(math.floor((1 - level) / 2 * (resamples - 1)))
    hi_i = int(math.ceil((1 + level) / 2 * (resamples - 1)))
    return est[lo_i], est[hi_i]


def within_model_sd(diffs_by_model):
    """The SD of the paired differences inside each model, pooled: the effect (a per-model constant) and its sign drop out. None with no degrees of freedom."""
    ss, df = 0.0, 0
    for v in diffs_by_model.values():
        if len(v) >= 2:
            m = _mean(v)
            ss += sum((x - m) ** 2 for x in v)
            df += len(v) - 1
    return math.sqrt(ss / df) if df else None


def standard_error(diffs_by_model, s):
    ns = [len(v) for v in diffs_by_model.values() if v]
    if not ns or s is None:
        return None
    return math.sqrt(sum(s * s / n for n in ns)) / len(ns)


def should_extend(rows, delta, repeats_done=REPEATS):
    """The extension rule. Reads only the spread of the paired differences inside each model and the number of pairs: never a mean, a sign or an arm label's
    effect. Returns {'extend': bool, 'why': str, 's_within', 'se', 'detectable'}."""
    if not _num(delta) or delta <= 0:
        raise BenchmarkError('delta must be a positive number')
    diffs = {m: [d for _, d in v] for m, v in paired_differences(rows).items()}
    if repeats_done >= EXTENDED_REPEATS:
        return {'extend': False, 'why': 'already at %d repeats: one extension at most' % EXTENDED_REPEATS, 's_within': None, 'se': None, 'detectable': None}
    s = within_model_sd(diffs)
    se = standard_error(diffs, s)
    if se is None:
        return {'extend': False, 'why': 'too few paired cells to measure the spread; no extension', 's_within': s, 'se': se, 'detectable': None}
    detectable = DETECTABLE_SE_MULTIPLE * se
    return {'extend': detectable > delta, 'why': 'smallest pooled difference the data could see %.4f %s delta %.4f' % (detectable, '>' if detectable > delta else '<=', delta),
            's_within': s, 'se': se, 'detectable': detectable}


def primary_result(rows):
    """The pre-registered primary result. Never raises on odd rows; counts what it is given."""
    diffs = {m: [d for _, d in v] for m, v in paired_differences(rows).items()}
    drop = dropped_pairs(rows)
    enough = [m for m, v in diffs.items() if len(v) >= MIN_PAIRS_PER_MODEL]
    est = pooled_estimate(diffs)
    ci = bootstrap_interval(diffs) if diffs else None
    too_many = any(((drop['unscored_in_profile'][p] + drop['counted_as_zero'][p]) / drop['cells']) > MAX_DROPPED_FRACTION for p in PROFILE_ORDER) if drop['cells'] else False
    tampered = drop['duplicate_rows'] > 0 or drop['malformed_rows'] > 0
    if ci is None or len(enough) < MIN_MODELS_FOR_VERDICT or too_many or tampered:
        verdict = 'inconclusive'
    elif ci[0] > 0:
        verdict = 'full_better'
    elif ci[1] < 0:
        verdict = 'bare_better'
    else:
        verdict = 'not_shown'
    return {'metric': PRIMARY_METRIC, 'better': PRIMARY_BETTER, 'verdict': verdict, 'pooled_mean_diff': None if est is None else round(est, 6),
            'interval_95': None if ci is None else [round(ci[0], 6), round(ci[1], 6)], 'models_with_enough_pairs': sorted(enough),
            'pairs_per_model': {m: len(v) for m, v in sorted(diffs.items())}, 'dropped': drop,
            'complete_case': _complete_case(rows),
            'rule': 'an episode that ran but was not scored counts as zero orders met in its profile; a provider loss drops the cell; a verdict needs enough models, '
                    'at most %d percent of cells lost or zeroed per profile, and no duplicate or malformed rows' % int(MAX_DROPPED_FRACTION * 100)}


def _complete_case(rows):
    """The same estimate on scored episodes only, shown beside the primary result so a reader can see how much rests on lost episodes."""
    diffs = {m: [d for _, d in v] for m, v in paired_differences(rows, itt=False).items()}
    est, ci = pooled_estimate(diffs), (bootstrap_interval(diffs) if diffs else None)
    return {'pooled_mean_diff': None if est is None else round(est, 6), 'interval_95': None if ci is None else [round(ci[0], 6), round(ci[1], 6)],
            'pairs_per_model': {m: len(v) for m, v in sorted(diffs.items())}}


def summarize(rows):
    """Primary result, then everything else, shown and not declared. No claim about model ability."""
    eps = episode_rows(rows)
    per = {}
    for r in eps:
        per.setdefault(r['model'], {}).setdefault(r['arm'], []).append(r)
    table = {}
    for model, by in sorted(per.items()):
        for p, rs in sorted(by.items()):
            body = {'episodes': len(rs), 'completed': sum(1 for r in rs if r['row'].get('completed')), 'scored': sum(1 for r in rs if r['row'].get('scored')),
                    'timed_out': sum(1 for r in rs if 'timed out' in str(r.get('stop') or '')), 'invalid_actions': sum(x for x in (r['row'].get('invalid_actions') for r in rs) if isinstance(x, (int, float)) and not isinstance(x, bool)),
                    'requests': sum(r.get('requests') or 0 for r in rs), 'inr': round(sum(r.get('inr') or 0.0 for r in rs), 4)}
            for m in (PRIMARY_METRIC,) + tuple(x for x, _ in SECONDARY_METRICS):
                vals = [_metrics(r).get(m) for r in rs if r['row'].get('scored')]
                vals = [v for v in vals if _num(v)]
                body['mean_' + m] = None if not vals else round(sum(vals) / len(vals), 4)
            table.setdefault(model, {})[p] = body
    secondary = {}
    for m, better in ((PRIMARY_METRIC, PRIMARY_BETTER),) + SECONDARY_METRICS:
        secondary[m] = {'better_is': better, 'per_model_mean_diff': {mod: (None if not v else round(_mean([d for _, d in v]), 4))
                                                                      for mod, v in sorted(paired_differences(rows, m).items())}}
    return {'kind': 'pooled paired comparison', 'primary': primary_result(rows), 'per_model_profile': table, 'secondary': secondary,
            'note': 'the primary result is pooled over models; per-model differences are shown, not declared. Nothing here is a claim about model ability or training value.'}


# ---- the driver
class MachineCutOff(Exception):
    """Raised when an episode was cut off by OUR machine (a Harbor trial that produced no verdict and no world record, the container or its daemon dying),
    not by the model. It is not a score: the run is left interrupted and resumable, and the episode is rerun once from the start."""

    def __init__(self, message, sarvam_requests=0):
        super().__init__(message)
        n = sarvam_requests
        self.sarvam_requests = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


HARBOR_SECONDS_PER_EPISODE = 65           # measured by the Harbor thread with stand-ins: container build and start, checker container, teardown
MODEL_SECONDS_PER_EPISODE = (30, 90, 300)  # low, central, high guess for the model's own time in one episode (not measured on v0.9; the 1,200 s cap is the hard limit)


class BenchmarkRun(hp.PilotRun):
    """The pilot driver with the profile as the arm, the pooled summary as the result, and the one extension step.

    `run` mirrors `PilotRun.run` (and so `Run.run`): a later change to either must be mirrored here. The extension decision is a pure function of the committed
    rows, so a resumed run reaches the same decision."""

    def __init__(self, plan, step_check=None, extension_approved=False, extension_declined=False, allow_third_attempt=False, price_check=None, **kw):
        self._price_check = price_check        # () -> (ok, detail), asked before every episode: a run that crosses the introductory-price cutoff pauses, resumable
        self._allow_third = allow_third_attempt is True        # the owner's separate yes to one more attempt of an episode that was cut off twice
        self._prior = {}
        if plan.get('schema') != SCHEMA:
            raise hbr.RunStopped('plan_schema', 'not a benchmark plan')
        self._step_check = step_check
        self._extension_approved = extension_approved is True        # the extra spend of repeats 4 and 5 needs the owner's separate yes, given on a RESUME
        self._extension_declined = extension_declined is True
        if self._extension_approved and self._extension_declined:
            raise hbr.RunStopped('extension_flags', 'approve and decline the extension are exclusive')
        hbr.Run.__init__(self, plan, **kw)
        cap = (plan.get('stops') or {}).get('provider_request_cap')
        if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0:
            self.budget.request_cap = cap                               # sized from the plan's own worst-case request totals (hashed with the plan)

    def start(self):
        prior = {}
        if self.resume_run_id is not None:       # the base start() rebuilds the state from a fixed key list: read ours first and seed them BEFORE its claim push
            self.remote.fetch()
            text = self.remote.remote_file('%s/%s/state.json' % (hbr.RUNS_REL, self.resume_run_id))
            try:
                old = json.loads(text) if text else {}
            except ValueError as exc:
                raise hbr.RunStopped('resume_mismatch', 'the run state on the remote cannot be read') from exc
            for k, kind in (('started', dict), ('reruns', list), ('cut_off_sarvam_requests', int)):
                if k in old:
                    if not isinstance(old[k], kind) or isinstance(old[k], bool):
                        raise hbr.RunStopped('resume_mismatch', 'the run state has a malformed %s record; not resetting it' % k)
                    prior[k] = old[k]
        self._prior = prior
        run_id = super().start()
        self.budget.sarvam_requests += self.state.get('cut_off_sarvam_requests', 0)       # requests of cut-off episodes have no row: they are counted from the state
        return run_id

    def _persist(self, status, message):
        if self.__dict__.get('_prior') is not None and hasattr(self, 'state'):     # in every push, from the claim push on: the counts are never absent from the remote
            self.state.setdefault('started', self._prior.get('started', {}))
            self.state.setdefault('reruns', self._prior.get('reruns', []))
            self.state.setdefault('cut_off_sarvam_requests', self._prior.get('cut_off_sarvam_requests', 0))
        return super()._persist(status, message)

    def _step(self, step):
        """A started record is pushed BEFORE the episode and the row after it. A step with a started record and no row was cut off (our runner or machine
        died): it is rerun once from the start (its first spend stays counted, the ledger reserved it before sending) and listed in the result. A second cut-off
        stops the run for the owner. An episode the MODEL ended (timeout, unfinished) always has a row and still scores zero."""
        k = '|'.join(str(x) for x in self._key(step))
        started = self.state.setdefault('started', {})
        n = started.get(k, 0)
        if n >= 2 and not (self._allow_third and n == 2):
            raise hbr.RunStopped('checkpoint', 'cut_off_twice: this episode was cut off twice (%s). The owner decides. Resume with --ack-checkpoint --takeover '
                                 '--allow-third-attempt to give it one more attempt; it is never scored as zero' % k)
        started[k] = n + 1
        if n >= 1:
            self.state.setdefault('reruns', []).append({'step': k, 'attempt': n + 1, 'why': 'the earlier attempt left a started record and no result row (our '
                                                         'machine, the runner or an interrupt ended it); its spend stays counted', 'utc': hbr._utc()})
        self._persist('active', 'started %s (attempt %d)' % (k, n + 1))
        try:
            super()._step(step)
        except MachineCutOff as exc:
            self.state['cut_off_sarvam_requests'] = self.state.get('cut_off_sarvam_requests', 0) + exc.sarvam_requests
            self.budget.sarvam_requests += exc.sarvam_requests
            raise

    def _record(self, step, result, extra):
        row = super()._record(step, result, extra)
        row['attempt'] = (self.state.get('started') or {}).get('|'.join(str(x) for x in self._key(step)), 1)
        return row

    def _live_rows(self):
        """The rows of models that were not set aside (a model not tested contributes nothing to the pooled result)."""
        gone = set(self.state['excluded'])
        return [r for r in self.rows if not (isinstance(r, dict) and r.get('model') in gone)]

    def extension_steps(self):
        """The extension queue if the rule says extend and the first three repeats are all in (done or excluded), else []."""
        ext = self.plan['extension']
        steps = [s for s in self.queue if s['kind'] == 'episode']
        done = {self._key(r) for r in self.rows}
        if any(self._key(s) not in done and s['model'] not in self.state['excluded'] for s in steps):
            return []
        first = [r for r in self._live_rows() if isinstance(r, dict) and isinstance(r.get('repeat'), int) and r['repeat'] <= self.plan['repeats']]
        decision = should_extend(first, ext['delta_otif'], self.plan['repeats'])      # repeats 1 to 3 only: the same decision on every resume
        self.state['extension_decision'] = {k: (None if v is None else (round(v, 6) if isinstance(v, float) else v)) for k, v in decision.items()}
        return list(ext['queue']) if decision['extend'] else []

    def run(self):
        if self._extension_approved and self.resume_run_id is None:
            raise hbr.RunStopped('extension_approval_needs_resume', 'the extension is the owner\'s separate yes, given after the run has stopped for it (resume it by name)')
        run_id = self.start()
        done = {self._key(r) for r in self.rows}
        try:
            extended = False
            queue = list(self.queue)
            i = 0
            while True:
                if i >= len(queue):
                    if extended:
                        break
                    extended = True
                    more = self.extension_steps()
                    if not more:
                        break
                    if self._extension_declined:
                        self.state['extension_outcome'] = 'declined by the owner'
                        break
                    if not self._extension_approved:
                        self.state['extension_outcome'] = 'waiting for the owner'
                        raise hbr.RunStopped('checkpoint', 'extension: the spread says 3 repeats cannot see the owner delta; repeats 4 and 5 need the owner\'s own yes. '
                                             'Resume with --ack-checkpoint and --approve-extension, or --decline-extension to finish on 3 repeats')
                    self.state['extension_outcome'] = 'approved by the owner'
                    queue += more
                    continue
                step = queue[i]
                i += 1
                if step['model'] in self.state['excluded']:
                    continue
                if self._key(step) in done:
                    self._maybe_checkpoint(step)
                    continue
                if self._price_check is not None:
                    ok_price, why_price = self._price_check()
                    if not ok_price:
                        raise hbr.RunStopped('checkpoint', 'introductory_prices: %s. The run is paused; resume it with --ack-checkpoint --takeover once the price read is recorded' % why_price)
                if self._step_check is not None and not self._step_check():
                    raise hbr.RunStopped('benchmark_files_changed', 'a profile, decision list, skill or benchmark file changed after launch')
                self._step(step)
                done.add(self._key(step))
                self._maybe_checkpoint(step)
            return self._finish()
        except hbr.RunStopped as exc:
            if exc.reason not in ('push_failed', 'claim_lost'):
                self._stop(exc)
            raise
        except BaseException:
            try:
                self._persist('active', 'interrupted by an unexpected error')
            except hbr.RunStopped:
                pass
            raise

    def _finish(self):
        summary = summarize(self._live_rows())
        passed = [m['id'] for m in self.plan['models'] if m['id'] not in self.state['excluded']]
        self.state['result'] = {'verdict': summary['primary']['verdict'], 'kind': 'pooled paired comparison', 'models': passed, 'excluded': self.state['excluded'],
                                'spent_inr_this_run': round(self._spent() - self.budget.spent_at_start, 4)}
        hbr._write(self.run_dir / 'result.json', json.dumps(dict(summary, run_id=self.state['run_id'], plan_sha256=self.plan['plan_sha256'], models=passed,
                                                                 excluded=self.state['excluded'], extension_decision=self.state.get('extension_decision'),
                                                                 extension_outcome=self.state.get('extension_outcome'), reruns=self.state.get('reruns', []),
                                                                 internal_only_models=[m['id'] for m in self.plan['models'] if m['provider'] == 'nvidia'],
                                                                 internal_only_note='NVIDIA trial route: these models\' outputs are for internal testing and are not to be distributed'),
                                                            indent=1, sort_keys=True) + '\n')
        self._persist('finished', 'finished: pooled benchmark result')
        return {'verdict': summary['primary']['verdict'], 'summary': summary}
