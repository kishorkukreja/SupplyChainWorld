"""The Pi bare check plan as data and rules (pure code: no model, no network, no key, no world).

Question the run answers: with the same world, checker, fixtures and models as eval19-5, does stock Pi bare behave close enough to the
eval19-5 loop (v0.7) to serve as the baseline arm? It is a screen for breakage and large differences, not a benchmark, and it says
nothing about model ability. Every business number is PROVISIONAL, needs practitioner value; review so far is owner review only.

Everything a decision depends on is fixed here, before any result exists: the queue, the probe rule, the stop rules, the equivalence
rule, the seed of the one Monte Carlo step, and the allowance rule. `decide` is a pure function of two lists of episode rows.

This file imports no world, runner, checker or adapter (an AST test enforces it). Prices and the ledger state are passed in.
"""
import hashlib
import json
import math
import random

SCHEMA = 'harness-bare-check-plan-1'

MODELS = (
    {'id': 'sarvam-105b', 'provider': 'sarvam', 'label': 'Sarvam 105B'},
    {'id': 'prime-intellect/intellect-4:free', 'provider': 'openrouter', 'label': 'Intellect 4'},
    {'id': 'glm5.3-flash', 'provider': 'sarvam', 'label': 'GLM 5.3 flash'},
    {'id': 'nvidia/nemotron-3-ultra-550b-a55b:free', 'provider': 'openrouter', 'label': 'Nemotron 3 Ultra'},
    {'id': 'deepseekv4.1-flash-1017', 'provider': 'sarvam', 'label': 'DeepSeek V4.1 flash'},
    {'id': 'recursive/flint-v1.0:free', 'provider': 'openrouter', 'label': 'Flint v1.0'},
)
# the follow-up (issue #131): the two free models the first run did not test. Flint v1.1 by its exact id, never the "latest" alias.
# Neither has eval19-5 rows, so nothing in the follow-up is compared with the old harness: it is a first look at two new models.
FOLLOW_UP_MODELS = (
    {'id': 'prime-intellect/intellect-4:free', 'provider': 'openrouter', 'label': 'Intellect 4'},
    {'id': 'recursive/flint-v1.1:free', 'provider': 'openrouter', 'label': 'Flint v1.1'},
)
# the NVIDIA plan (issue #135): the owner's trial key on the NVIDIA API catalog, two models by exact id. Nemotron 3 Ultra is the same family as the
# OpenRouter route of the first run, but another host and build, so it is NOT compared with those rows; Qwen4 is new. A first look at two models.
NVIDIA_MODELS = (
    {'id': 'nvidia/nemotron-3-ultra-550b-a55b', 'provider': 'nvidia', 'label': 'Nemotron 3 Ultra (NVIDIA route)'},
    {'id': 'qwen/qwen4-35b-a3b', 'provider': 'nvidia', 'label': 'Qwen4 35B-A3B (NVIDIA route)'},
)
# the Gemma 4 and DeepSeek 1214 plan (issue #133): two paid Sarvam models, by their exact API ids. Neither has eval19-5 rows (1214 is a new checkpoint
# of DeepSeek; Gemma 4 never ran on Sarvam), so nothing in it is compared with the old harness: it is a first look at two models.
GEMMA_DEEPSEEK_MODELS = (
    {'id': 'gemma4', 'provider': 'sarvam', 'label': 'Gemma 4 31B'},
    {'id': 'deepseekv4.1-flash-1214', 'provider': 'sarvam', 'label': 'DeepSeek V4.1 flash 1214'},
)
# every model any committed plan may run; a model outside this list is refused by the episode runner and the live transport
RUNNABLE_MODELS = MODELS + tuple(m for m in FOLLOW_UP_MODELS + GEMMA_DEEPSEEK_MODELS + NVIDIA_MODELS if m['id'] not in {x['id'] for x in MODELS})
FIXTURES = ('s07-sudden-5d', 's07-warned-delayed-10d', 's07-warned-no-delay-10d', 's07-multitier-cancel-10d', 's07-alt-cheaper-10d')
HORIZON_DAYS = {'s07-sudden-5d': 5, 's07-warned-delayed-10d': 10, 's07-warned-no-delay-10d': 10, 's07-multitier-cancel-10d': 10,
                's07-alt-cheaper-10d': 10}
PROBE_FIXTURE = 's07-sudden-5d'
REPEATS = 2
REQUESTS_PER_DAY = 6                  # per-episode request cap = 6 x horizon days, as in eval19-5 (length nudges included)

# ---- the equivalence rule (fixed before any result)
ALPHA_FLAG = 0.10                     # a liberal screen on purpose: a false alarm costs an investigation, a miss costs a wrong baseline
POWER = 0.80
SEED = 20261229
EXACT_LIMIT = 16                      # at most this many non-zero cell differences are enumerated exactly; more use the seeded resample
RESAMPLES = 20000
MIN_CELLS = 24                        # fewer comparable (model, fixture) cells than this: the verdict is `incomplete`
HARNESS_LOSS_LIMIT = 3
MAX_RUN_ALLOWANCE_INR = 10000  # the whole project total (a constant in code, hashed into the plan). The owner removed the separate INR 200 limit of a run on
                               # 2026-12-30 and the INR 10 limit of one episode on 2026-12-31 ("Dint I ask you to remove the limit"): a run is now bounded only by what
                               # is left of the INR 10000 total across all runs, the checkpoint pause, and the request count of one episode (which also bounds a runaway
                               # loop in a way that is not money). Plans made before 2026-12-31 carry the old text and keep it.
PROVIDER_LOSS_LIMIT = 0.25                  # more than this share of Pi episodes lost to the provider: no verdict, rerun first
                                            # (HARNESS_LOSS_LIMIT above: more episodes lost to the harness than this is `invalid`)
PAIRED_METRICS = (('net_cost', 'lower'), ('unit_days_late', 'lower'), ('otif_orders_met', 'higher'))
INVALID_ACTIONS = 'invalid_actions'

# ---- stops and the allowance rule
PROVIDER_REQUEST_CAP = 1500           # per provider, whole run, retries included; the shim also caps each episode
CHECKPOINT_FACTOR = 1.5               # after the first Sarvam model: spend above 1.5 x its estimate pauses the run for a decision
BREAKER = {'consecutive_429': 6, 'consecutive_403': 2}
EPISODE_STOPS = ('provider_stopped', 'pi_error', 'no_world_record', 'not_sent')


class BareCheckError(ValueError):
    """Malformed input to a rule. Raised instead of guessing; state is never changed by it."""


# ============================================================================ the queue
def build_queue(models=MODELS):
    """One probe per model, then that model's 10 episodes (repeat 1 over the five fixtures, then repeat 2). Models run in order,
    one episode at a time. The probe is repeat 0 of the probe fixture and is not one of the 10."""
    queue = []
    for m in models:
        queue.append({'kind': 'probe', 'model': m['id'], 'provider': m['provider'], 'fixture_id': PROBE_FIXTURE, 'repeat': 0})
        for r in range(1, REPEATS + 1):
            for f in FIXTURES:
                queue.append({'kind': 'episode', 'model': m['id'], 'provider': m['provider'], 'fixture_id': f, 'repeat': r})
    return queue


def episode_request_cap(fixture_id):
    return REQUESTS_PER_DAY * HORIZON_DAYS[fixture_id]


# ============================================================================ the public model list
# the price fields every free listing must carry, each as the string "0"; a missing one is a refusal
FREE_PRICE_KEYS = ('prompt', 'completion')


def free_listing_problems(model_ids, listing):
    """Why a model may not run: not on the public OpenRouter list, or any of its prices is not exactly 0. `listing` is the `data` list of the public
    models endpoint. Returns a list of strings, empty when every model is listed and free. Anything odd in the listing is a problem, never a pass:
    the first live run set aside a model whose free slug had been removed (HTTP 404 on every request)."""
    if not isinstance(listing, list):
        return ['the public model list could not be read']
    entries = {}
    for m in listing:
        if isinstance(m, dict) and isinstance(m.get('id'), str):
            entries.setdefault(m['id'], []).append(m)
    problems = []
    for mid in model_ids:
        found = entries.get(mid, [])
        if not found:
            problems.append('%s is not on the public model list' % mid)
            continue
        if len(found) > 1:
            problems.append('%s is on the public model list more than once' % mid)
            continue
        if not mid.endswith(':free'):
            problems.append('%s is not a ":free" model id' % mid)
            continue
        pricing = found[0].get('pricing')
        if not isinstance(pricing, dict) or not pricing:
            problems.append('%s has no price on the public model list' % mid)
            continue
        missing = [k for k in FREE_PRICE_KEYS if k not in pricing]
        if missing:
            problems.append('%s: no price for %s' % (mid, ', '.join(missing)))
            continue
        for k, v in pricing.items():
            try:
                free = type(v) is str and bool(v.strip()) and float(v) == 0.0
            except (TypeError, ValueError):
                free = False
            if not free:
                problems.append('%s: price %s is not 0' % (mid, k))
                break
    return problems


# ============================================================================ the probe
def probe_verdict(result, provider):
    """Verdict on the first (probe) episode of a model. `result` is a dict of facts read from the episode, never from the model:
    accepted_actions, refused_by_shim, leaks, feasible, replay, provider_stopped, cut_replies, translated, spent_inr (Sarvam), pass
    fields as booleans or numbers. Returns (verdict, reasons) with verdict one of 'pass', 'retry_translated', 'exclude'.

    pass: a real multi-turn episode ran, the world accepted at least 3 actions, the checker found it feasible and replayed it,
    nothing was refused by the shim or stopped by the provider, no leak, at most 1 cut reply, and a Sarvam call was priced.
    No accepted action and no translation yet, on an OpenRouter model: one retry with translation (see the plan for why this is
    unlikely to work). Everything else: the model is excluded from the full set and reported; nobody is substituted."""
    if not isinstance(result, dict) or provider not in ('openrouter', 'sarvam', 'nvidia'):
        raise BareCheckError('probe result must be a dict and provider openrouter, sarvam or nvidia')
    need = ('accepted_actions', 'refused_by_shim', 'leaks', 'feasible', 'replay', 'provider_stopped', 'cut_replies', 'translated',
            'harness_error', 'completed')
    for k in need:
        if k not in result:
            raise BareCheckError('probe result misses %r' % k)
    reasons = []
    if result['harness_error'] is not False:
        reasons.append('Pi errored or the world record is missing')
    if result['completed'] is not True:
        reasons.append('the probe episode did not reach the end of its horizon')
    if not _count(result['accepted_actions']) >= 3:
        reasons.append('fewer than 3 accepted actions')
    if _count(result['refused_by_shim']) > 0:
        reasons.append('the shim refused a request')
    if result['provider_stopped']:
        reasons.append('the provider was stopped')
    if _count(result['leaks']) > 0:
        reasons.append('a leak flag')
    if result['feasible'] is not True or result['replay'] is not True:
        reasons.append('checker or replay not clean')
    if _count(result['cut_replies']) > 1:
        reasons.append('more than one cut reply')
    if provider == 'sarvam' and not (isinstance(result.get('spent_inr'), (int, float)) and not isinstance(result.get('spent_inr'), bool)
                                     and result['spent_inr'] > 0):
        reasons.append('no Sarvam call was priced')
    if not reasons:
        return 'pass', []
    if result.get('provider_limited') is True and _count(result['accepted_actions']) == 0 and result['harness_error'] is False \
            and _count(result['leaks']) == 0:
        return 'not_tested', ['the provider rate-limited the model (HTTP 429); its tool calling was not tested'] + reasons
    if (provider in ('openrouter', 'nvidia') and _count(result['accepted_actions']) == 0 and _count(result['translated']) == 0
            and not result['provider_stopped'] and _count(result['refused_by_shim']) == 0):
        return 'retry_translated', reasons
    return 'exclude', reasons


def _count(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or x < 0:
        raise BareCheckError('a count must be a non-negative number')
    return x


# ============================================================================ exact and seeded statistics
def fisher_one_sided_worse(x_pi, n_pi, x_ref, n_ref):
    """P(this few completed or fewer in the Pi group | the totals are fixed), the exact hypergeometric lower tail."""
    for v in (x_pi, n_pi, x_ref, n_ref):
        if type(v) is not int or v < 0:
            raise BareCheckError('counts must be non-negative integers')
    if x_pi > n_pi or x_ref > n_ref or n_pi == 0 or n_ref == 0:
        raise BareCheckError('inconsistent counts')
    total, k = n_pi + n_ref, x_pi + x_ref
    denom = math.comb(total, k)
    return sum(math.comb(n_pi, i) * math.comb(n_ref, k - i) for i in range(0, x_pi + 1) if 0 <= k - i <= n_ref) / denom


def signflip_p(diffs, two_sided=True, seed=SEED):
    """Sign-flip test of 'the mean of these paired differences is zero'. Exact up to EXACT_LIMIT non-zero differences, then a
    resample with a fixed seed (deterministic). Returns a p-value in (0, 1]."""
    if not isinstance(diffs, (list, tuple)) or not all(isinstance(d, (int, float)) and not isinstance(d, bool) and math.isfinite(d) for d in diffs):
        raise BareCheckError('differences must be finite numbers')
    nz = [d for d in diffs if d != 0]
    if not nz:
        return 1.0
    obs = sum(nz)
    k = len(nz)
    stat = (lambda s: abs(s)) if two_sided else (lambda s: s)
    target = stat(obs)
    if k <= EXACT_LIMIT:
        hits = 0
        for mask in range(1 << k):
            s = sum(d if (mask >> i) & 1 else -d for i, d in enumerate(nz))
            if stat(s) >= target - 1e-12:
                hits += 1
        return hits / (1 << k)
    rng = random.Random(seed)
    hits = 1
    for _ in range(RESAMPLES):
        s = sum(d if rng.random() < 0.5 else -d for d in nz)
        if stat(s) >= target - 1e-12:
            hits += 1
    return hits / (RESAMPLES + 1)


def fisher_detectable_drop(n_pi, n_ref, p_ref, alpha=ALPHA_FLAG, power=POWER):
    """Smallest drop in the true completion rate (Pi below the reference rate p_ref) the one-sided Fisher screen detects with the
    stated power at these sample sizes. Exact over the two binomials. Returns None if no drop up to p_ref is detectable."""
    if not (0 < p_ref < 1) or n_pi < 1 or n_ref < 1:
        raise BareCheckError('p_ref must be in (0, 1) and sample sizes positive')
    rejects = {}
    for a in range(n_pi + 1):
        for b in range(n_ref + 1):
            rejects[(a, b)] = fisher_one_sided_worse(a, n_pi, b, n_ref) < alpha

    def pmf(n, p, i):
        return math.comb(n, i) * p ** i * (1 - p) ** (n - i)
    d = 0.01
    while d < p_ref:
        pa = p_ref - d
        pw = sum(pmf(n_pi, pa, a) * pmf(n_ref, p_ref, b) for a in range(n_pi + 1) for b in range(n_ref + 1) if rejects[(a, b)])
        if pw >= power:
            return round(d, 2)
        d = round(d + 0.01, 2)
    return None


def _z(p):
    """Standard normal quantile (Acklam's rational approximation, accurate to about 1e-9)."""
    a = [-39.69683028665376, 220.9460984245205, -275.9285104469687, 138.357751867269, -30.66479806614716, 2.506628277459239]
    b = [-54.47609879822406, 161.5858368580409, -155.6989798598866, 66.80131188771972, -13.28068155288572]
    c = [-0.007784894002430293, -0.3223964580411365, -2.400758277161838, -2.549732539343734, 4.374664141464968, 2.938163982698783]
    d = [0.007784695709041462, 0.3224671290700398, 2.445134137142996, 3.754408661907416]
    if not 0 < p < 1:
        raise BareCheckError('p must be in (0, 1)')
    lo = 0.02425
    if p < lo:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > 1 - lo:
        return -_z(1 - p)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def detectable_shift(within_cell_sd, cells, alpha=ALPHA_FLAG, power=POWER):
    """Smallest true mean shift (in the metric's own relative unit) the paired cell test detects, by a normal approximation:
    (z_(1-alpha/2) + z_power) x sd_diff / sqrt(cells). Each cell mean has 2 repeats on each side, so sd_diff = the within-cell sd of one
    episode. It leaves out real model-by-fixture differences between the loops, so it is a floor, and the true limit is higher."""
    if not (isinstance(within_cell_sd, (int, float)) and within_cell_sd >= 0 and type(cells) is int and cells >= 1):
        raise BareCheckError('within_cell_sd must be >= 0 and cells a positive integer')
    return (_z(1 - alpha / 2) + _z(power)) * within_cell_sd / math.sqrt(cells)


# ============================================================================ the equivalence rule
_ROW_KEYS = ('model', 'fixture_id', 'repeat', 'completed', 'scored', 'feasible', 'replay', 'leaks', 'invalid_actions', 'metrics')


def _check_rows(rows, name):
    if not isinstance(rows, (list, tuple)):
        raise BareCheckError('%s must be a list of episode rows' % name)
    for r in rows:
        if not isinstance(r, dict) or any(k not in r for k in _ROW_KEYS):
            raise BareCheckError('%s has a row without the required fields %s' % (name, _ROW_KEYS))
        if not isinstance(r['model'], str) or r['fixture_id'] not in FIXTURES or type(r['repeat']) is not int:
            raise BareCheckError('%s has a row with a bad model, fixture or repeat' % name)
        if name == 'pi' and not 1 <= r['repeat'] <= REPEATS:
            raise BareCheckError('pi has a row with repeat %r: episodes are repeats 1 to %d (repeat 0 is the probe)' % (r['repeat'], REPEATS))
        if name == 'pi':
            z = r.get('zero_quantity_accepted')
            if type(z) is not int or z < 0:
                raise BareCheckError('pi: every row needs zero_quantity_accepted as an integer of at least 0 (a missing count is not zero)')
        for k in ('harness_loss', 'provider_loss'):
            if k in r and type(r[k]) is not bool:
                raise BareCheckError('%s: %s must be true or false' % (name, k))
        for k in ('completed', 'scored'):
            if type(r[k]) is not bool:
                raise BareCheckError('%s: %s must be true or false' % (name, k))
        if r['scored']:
            m = r['metrics']
            if not isinstance(m, dict) or any(not isinstance(m.get(k), (int, float)) or isinstance(m.get(k), bool) or not math.isfinite(m.get(k))
                                              for k, _ in PAIRED_METRICS):
                raise BareCheckError('%s: a scored row needs finite metrics %s' % (name, [k for k, _ in PAIRED_METRICS]))
            ia = r['invalid_actions']
            if not isinstance(ia, (int, float)) or isinstance(ia, bool) or not math.isfinite(ia) or ia < 0:
                raise BareCheckError('%s: a scored row needs invalid_actions >= 0' % name)
    keys = [(r['model'], r['fixture_id'], r['repeat']) for r in rows]
    if len(set(keys)) != len(keys):
        raise BareCheckError('%s has two rows for the same model, fixture and repeat' % name)


def _cells(rows, key):
    out = {}
    for r in rows:
        if r['scored']:
            out.setdefault((r['model'], r['fixture_id']), []).append(key(r))
    return {c: sum(v) / len(v) for c, v in out.items()}


def reference_scales(ref_rows):
    """Per fixture and metric, the size of the reference values (mean absolute value, at least 1). Computed from the reference
    only, so it cannot move with the Pi results."""
    scales = {}
    for f in FIXTURES:
        sel = [r for r in ref_rows if r['fixture_id'] == f and r['scored']]
        for name in [k for k, _ in PAIRED_METRICS] + [INVALID_ACTIONS]:
            vals = [abs(r['metrics'][name]) if name != INVALID_ACTIONS else abs(r['invalid_actions']) for r in sel]
            scales[(f, name)] = max(1.0, sum(vals) / len(vals)) if vals else 1.0
    return scales


def within_cell_sd(ref_rows, metric):
    """Within-cell sd of one episode, relative to the fixture scale, from the reference's own repeat pairs (the noise floor)."""
    scales = reference_scales(ref_rows)
    pairs = {}
    for r in ref_rows:
        if r['scored']:
            v = r['invalid_actions'] if metric == INVALID_ACTIONS else r['metrics'][metric]
            pairs.setdefault((r['model'], r['fixture_id']), []).append(v / scales[(r['fixture_id'], metric)])
    diffs = [v[0] - v[1] for v in pairs.values() if len(v) == 2]
    if not diffs:
        raise BareCheckError('no complete repeat pairs in the reference')
    return math.sqrt(sum(d * d for d in diffs) / (2 * len(diffs)))


def decide(ref_rows, pi_rows, models=None):
    """The rule. Inputs are lists of episode rows (fields in _ROW_KEYS, plus optional `harness_loss` and `provider_loss` flags on Pi
    rows). `models` limits both sides to the models that passed the probe (default: every model in the Pi rows).

    invalid     a scored Pi episode that the checker finds infeasible or not replayable, an observation leak, an accepted
                zero or negative quantity, or more than HARNESS_LOSS_LIMIT episodes lost to the harness. Harness or checker problem,
                never a result about Pi bare.
    incomplete  fewer than MIN_CELLS comparable (model, fixture) cells.
    flagged     at least one screen below crossed (p < ALPHA_FLAG): completed episodes lower than the reference (one-sided Fisher),
                or the paired relative difference of invalid actions, net cost, unit days late or on-time orders (two-sided sign
                flip). Differences are expected by design (no rolling window, Pi's own tool names and two prompt lines), so the
                question is whether they are large, and the cause is looked for in the records before Pi bare is used as a baseline.
    consistent  none crossed. This means "no difference detected at this sample size", never "equal". See `limits`."""
    _check_rows(ref_rows, 'reference')
    _check_rows(pi_rows, 'pi')
    if models is None:
        models = sorted({r['model'] for r in pi_rows})
    if not isinstance(models, (list, tuple)) or not all(isinstance(m, str) for m in models):
        raise BareCheckError('models must be a list of ids')
    ref_models = {r['model'] for r in ref_rows}
    compared = [m for m in models if m in ref_models]          # a model with no eval19-5 rows (Intellect 4) is run and checked, never compared
    ref = [r for r in ref_rows if r['model'] in compared]
    pi_all = [r for r in pi_rows if r['model'] in models]
    harness_lost = [r for r in pi_all if r.get('harness_loss')]
    provider_lost = [r for r in pi_all if r.get('provider_loss')]
    pi = [r for r in pi_all if r['model'] in compared and not r.get('harness_loss') and not r.get('provider_loss')]
    reasons, tests = [], {}
    # integrity is judged on EVERY Pi row, including rows set aside as lost: a leak or a non-positive quantity is a problem whatever else
    # went wrong, and a lost row that has a checker verdict must not hide it
    hard = [r for r in pi_all if _leaks(r) or r.get('zero_quantity_accepted')
            or (r['scored'] and (r['feasible'] is not True or r['replay'] is not True))]
    if hard:
        reasons.append('integrity: %d Pi episode(s) infeasible, not replayable, leaking or with a non-positive quantity accepted' % len(hard))
    if len(provider_lost) > PROVIDER_LOSS_LIMIT * max(1, len(pi_all)):
        reasons.append('provider losses: %d of %d episodes lost to the provider (limit %.0f%%); rerun them first, the result says nothing yet'
                       % (len(provider_lost), len(pi_all), 100 * PROVIDER_LOSS_LIMIT))
    if len(harness_lost) > HARNESS_LOSS_LIMIT:
        reasons.append('harness losses: %d episodes lost to the harness (limit %d)' % (len(harness_lost), HARNESS_LOSS_LIMIT))
    not_compared = {m: {'episodes': sum(1 for r in pi_all if r['model'] == m), 'completed': sum(1 for r in pi_all if r['model'] == m and r['completed'])}
                    for m in models if m not in compared}
    out = {'models': list(models), 'compared_models': compared, 'not_compared': not_compared, 'episodes_pi': len(pi_all), 'harness_lost': len(harness_lost), 'provider_lost': len(provider_lost),
           'tests': tests, 'reasons': reasons}
    if reasons:
        out['verdict'] = 'invalid'
        return out
    x_pi, x_ref = sum(1 for r in pi if r['completed']), sum(1 for r in ref if r['completed'])
    tests['completed'] = {'pi': [x_pi, len(pi)], 'reference': [x_ref, len(ref)]}
    flags = []
    if pi and ref:
        p = fisher_one_sided_worse(x_pi, len(pi), x_ref, len(ref))
        tests['completed']['p_pi_worse'] = round(p, 4)
        if p < ALPHA_FLAG:
            flags.append('completed episodes: Pi %d of %d against reference %d of %d (one-sided p %.3f)' % (x_pi, len(pi), x_ref, len(ref), p))
    scales = reference_scales(ref_rows)
    cells_n = None
    for name, direction in [(m, d) for m, d in PAIRED_METRICS] + [(INVALID_ACTIONS, 'lower')]:
        kf = (lambda r, n=name: r['invalid_actions'] if n == INVALID_ACTIONS else r['metrics'][n])
        rc, pc = _cells(ref, kf), _cells(pi, kf)
        common = sorted(set(rc) & set(pc))
        cells_n = len(common) if cells_n is None else min(cells_n, len(common))
        diffs = [(pc[c] - rc[c]) / scales[(c[1], name)] for c in common]
        p = signflip_p(diffs) if diffs else 1.0
        mean = sum(diffs) / len(diffs) if diffs else 0.0
        tests[name] = {'cells': len(common), 'mean_relative_difference': round(mean, 4), 'p_two_sided': round(p, 4),
                       'better_is': direction}
        if p < ALPHA_FLAG:
            flags.append('%s: mean relative difference %+.2f over %d cells (p %.3f)' % (name, mean, len(common), p))
    out['cells'] = cells_n or 0
    if (cells_n or 0) < MIN_CELLS:
        out['verdict'] = 'incomplete'
        reasons.append('only %d comparable (model, fixture) cells; at least %d are needed' % (cells_n or 0, MIN_CELLS))
        return out
    out['verdict'] = 'flagged' if flags else 'consistent'
    reasons.extend(flags)
    return out


def _leaks(r):
    v = r['leaks']
    return (len(v) if isinstance(v, (list, tuple)) else v) or 0


# ============================================================================ cost
def calibrate_bytes_per_token(first_request_bytes, first_call_tokens):
    """bytes per token for one model, from Pi's measured first request and eval19-5's measured first-call prompt tokens, per fixture
    (median). An ESTIMATE: the two first requests are not byte for byte the same (Pi's tool names carry a prefix and Pi adds two
    prompt lines), so the ratio can be off by a few percent."""
    pairs = [(first_request_bytes[f], first_call_tokens[f]) for f in first_request_bytes if f in first_call_tokens
             and first_call_tokens[f]]
    if not pairs:
        raise BareCheckError('no fixture has both a measured request size and a measured token count')
    ratios = sorted(b / t for b, t in pairs)
    return ratios[len(ratios) // 2]


def project_prompt_bytes(request_bytes, calls):
    """Total request bytes of an episode with `calls` model calls, from the per-step sizes measured in the dry run; steps past the
    measured ones grow by the average measured step growth."""
    if not request_bytes or calls < 1:
        raise BareCheckError('need measured request sizes and at least one call')
    sizes = list(request_bytes)
    growth = (sizes[-1] - sizes[0]) / max(1, len(sizes) - 1)
    while len(sizes) < calls:
        sizes.append(sizes[-1] + growth)
    return sum(sizes[:calls])


def allowance_for(ledger_total_at_plan_inr):
    """What a run may spend, in INR: everything that was left of the INR 10000 total when the plan was made (no limit of its own)."""
    if not (isinstance(ledger_total_at_plan_inr, (int, float)) and not isinstance(ledger_total_at_plan_inr, bool)
            and math.isfinite(ledger_total_at_plan_inr) and 0 <= ledger_total_at_plan_inr < MAX_RUN_ALLOWANCE_INR):
        raise BareCheckError('the ledger total recorded in the plan must be a finite number of at least 0 and below INR %d' % MAX_RUN_ALLOWANCE_INR)
    return round(MAX_RUN_ALLOWANCE_INR - ledger_total_at_plan_inr, 6)


def _allowance_is_the_rule(allowance, recorded_total):
    try:
        return _num(recorded_total) and allowance == allowance_for(recorded_total)
    except BareCheckError:
        return False


class RunBudget:
    """The allowance of ONE run, shared by every episode in it. The shim's own cap is min(10000, spent so far + the allowance it is
    given), so giving each episode the full run allowance would let a run spend it once per episode. Instead each episode is given
    what is left: the run allowance minus what the ledger says this run has spent since it began. `spent_at_start` is the ledger's
    total spend when the run began, read once by the driver."""

    def __init__(self, allowance_inr, spent_at_start, request_cap=None):
        for name, v in (('allowance_inr', allowance_inr), ('spent_at_start', spent_at_start)):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0:
                raise BareCheckError('%s must be a finite number of at least 0' % name)
        if allowance_inr <= 0 or allowance_inr > MAX_RUN_ALLOWANCE_INR:
            raise BareCheckError('the run allowance must be above 0 and at most INR %d' % MAX_RUN_ALLOWANCE_INR)
        self.allowance_inr, self.spent_at_start = float(allowance_inr), float(spent_at_start)
        self.request_cap = PROVIDER_REQUEST_CAP if request_cap is None else request_cap
        self.sarvam_requests = 0

    @classmethod
    def from_plan(cls, plan):
        """The budget a real run must use: its start is the ledger total the PLAN recorded, not what the ledger says when the driver starts,
        so a crash and a restart do not forgive spend already made. Whatever the ledger holds above that figure counts as used."""
        try:
            sp = plan['spend']
            if plan.get('plan_sha256') != plan_hash(plan):
                raise BareCheckError('the plan\'s hash does not match its content')
            return cls(sp['allowance_inr'], sp['ledger_total_at_plan_inr'])
        except (KeyError, TypeError, AttributeError) as exc:
            raise BareCheckError('the plan does not carry the figures a run budget needs') from exc

    def used(self, spent_now):
        if not isinstance(spent_now, (int, float)) or isinstance(spent_now, bool) or not math.isfinite(spent_now) \
                or spent_now < self.spent_at_start:
            raise BareCheckError('the ledger total went down or cannot be read: the run stops')   # never read as zero spend
        return spent_now - self.spent_at_start

    def episode_allowance(self, spent_now):
        """What the next episode may spend, in INR: 0 when the run allowance is used up."""
        return max(0.0, self.allowance_inr - self.used(spent_now))

    def episode_cap(self, spent_now):
        """What the shim of ONE Sarvam episode may spend: what is left of the run allowance (the owner removed the separate INR 10 limit of an
        episode on 2026-12-31). A container that is displaced or lost mid-episode can leave spend that nobody counted, bounded by the
        episode's request count (`episode_request_cap`) times the worst-case price of one call, not by a money cap of its own."""
        return self.episode_allowance(spent_now)

    def may_start_sarvam_episode(self, spent_now, episode_request_cap):
        """(ok, reason). No Sarvam episode starts when the allowance is used up or when its worst-case requests would pass the run's
        provider request cap."""
        if self.episode_allowance(spent_now) <= 0:
            return False, 'the run allowance of INR %.2f is used up' % self.allowance_inr
        if self.sarvam_requests + episode_request_cap > self.request_cap:
            return False, 'the next episode could pass the run cap of %d Sarvam requests' % self.request_cap
        return True, ''

    def note_sarvam_requests(self, n):
        if type(n) is not int or n < 0:
            raise BareCheckError('request count must be an integer of at least 0')
        self.sarvam_requests += n


def checkpoint_ok(model_spend_inr, model_estimate_inr):
    """After a Sarvam model's probe and 10 episodes: False (pause and report) if it spent above CHECKPOINT_FACTOR x its estimate."""
    for v in (model_spend_inr, model_estimate_inr):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0:
            return False
    return model_spend_inr <= CHECKPOINT_FACTOR * model_estimate_inr


# ============================================================================ launch checks
def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def launch_checks(state):
    """Evaluate the launch conditions from facts the launch script gathered. `state` carries only booleans, counts and short strings,
    never a key value. Returns a list of {name, ok, detail}. A missing fact is a failure, never a pass."""
    if not isinstance(state, dict):
        raise BareCheckError('launch state must be a dict')
    s = state

    def get(*path, default=None):
        cur = s
        for p in path:
            if not isinstance(cur, dict) or p not in cur:
                return default
            cur = cur[p]
        return cur
    checks = [
        ('plan committed and unchanged', get('plan', 'committed') is True and get('plan', 'hash_matches') is True
         and get('plan', 'bound_matches') is True,
         'plan.json is in the committed tree, its hash equals the hash in the plan document, and the rule code, inputs and price table it '
         'names still hash to what it recorded'),
        ('price table re-read and confirmed', get('prices', 'confirmation_present') is True and get('prices', 'table_hash_matches') is True
         and get('prices', 'confirmed_age_days') is not None and 0 <= get('prices', 'confirmed_age_days') <= 3,
         'a confirmation file names the current table hash and is at most 3 days old'),
        ('ledger readable and current', get('ledger', 'opens') is True and get('ledger', 'in_sync_with_origin_main') is True
         and get('ledger', 'stop_events') == 0 and get('ledger', 'clean_worktree') is True,
         'the committed total ledger opens, equals origin/main, has no stop events and no uncommitted change'),
        ('allowance fits the remaining total', _num(get('ledger', 'remaining_inr')) and _num(get('plan', 'allowance_inr'))
         and 0 < get('plan', 'allowance_inr') <= MAX_RUN_ALLOWANCE_INR
         and _num(get('plan', 'ledger_total_at_plan_inr')) and _num(get('ledger', 'spent_inr'))
         and 0 < round(get('plan', 'ledger_total_at_plan_inr') + get('plan', 'allowance_inr') - get('ledger', 'spent_inr'), 6) <= get('plan', 'allowance_inr')   # rounded: 167.041461 + 200 - 167.041461 is 200.00000000000003 in floats
         and _allowance_is_the_rule(get('plan', 'allowance_inr'), get('plan', 'ledger_total_at_plan_inr')),
         'there is no limit of the run\'s own: the run may spend what was left of the INR %d total when the plan was made (the allowance equals '
         'INR %d minus the plan\'s recorded ledger total), the ledger never went below that recorded total, and some of the total is left' % (MAX_RUN_ALLOWANCE_INR, MAX_RUN_ALLOWANCE_INR)),
        ('keys present by name', (get('keys', 'SARVAM_API_KEY') is True or ('sarvam' not in (get('plan', 'providers') or ['sarvam'])
                                                                          and isinstance(get('plan', 'providers'), list)))
         and (get('keys', 'OPENROUTER_API_KEY') is True or ('openrouter' not in (get('plan', 'providers') or ['openrouter'])
                                                           and isinstance(get('plan', 'providers'), list)))
         and (get('keys', 'NVIDIA_API_KEY') is True or ('nvidia' not in (get('plan', 'providers') or ['nvidia'])
                                                       and isinstance(get('plan', 'providers'), list))),
         'only whether each variable is set; no value is read into any output; a provider the plan does not use needs no key'),
        ('one run at a time', get('run', 'other_run_active') is False and get('run', 'owner_go_present') is True,
         'no other run holds the ledger lock and the owner has given a go for this run'),
        ('pi pinned and installed', get('pi', 'version') == get('pi', 'pinned_version') and get('pi', 'version') is not None,
         'the installed Pi version equals the pinned one'),
        ('probe not skipped', get('plan', 'probe_first') is True, 'the queue puts each model probe before that model episodes'),
        ('free models still listed as free', get('models_free', 'checked') is True and get('models_free', 'problems') == [],
         'every OpenRouter model of the plan is on the public model list now, at price 0 (no model call; a list that cannot be read refuses)'),
    ]
    return [{'name': n, 'ok': bool(ok), 'detail': d} for n, ok, d in checks]


# ============================================================================ the plan document as data
def plan_hash(plan):
    """Hash of the plan without its own hash field, over canonical JSON."""
    body = {k: v for k, v in plan.items() if k != 'plan_sha256'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def build_plan(*, expected_sarvam_inr, estimate, reference_sha256, dry_run_sha256, limits, rule_files_sha256=None, price_table_sha256=None,
               ledger_total_at_plan_inr=None, models=MODELS, follow_up=None, addendum=None):
    """The machine-readable plan. `estimate` is the projected cost table, `limits` the statistics worked out from the reference."""
    expected_sarvam_inr = round(expected_sarvam_inr, 1)
    allowance = allowance_for(ledger_total_at_plan_inr)
    plan = {
        'schema': SCHEMA,
        'status': 'PLAN. Commit this file on its own before any model call. A plan committed after a call is not a pre-registration. '
                  'Merging the plan does not authorize the run: that needs the owner\'s separate go.',
        'review_status': 'owner review only, not independent practitioner review; every business number is PROVISIONAL, needs practitioner value',
        'purpose': 'Check that stock Pi bare behaves, on the same world, checker, fixtures and models, close enough to the eval19-5 loop '
                   '(v0.7) to serve as the baseline arm. A screen for breakage and large differences. Not a benchmark; no claim about '
                   'model ability, generalization or training value.',
        'models': [dict(m) for m in models],
        'fixtures': list(FIXTURES), 'probe_fixture': PROBE_FIXTURE, 'repeats': REPEATS,
        'queue_length': len(build_queue(models)), 'queue': build_queue(models),
        'per_episode_request_cap': {f: episode_request_cap(f) for f in FIXTURES},
        'stops': {'provider_request_cap': PROVIDER_REQUEST_CAP, 'breaker': BREAKER, 'episode_stops': list(EPISODE_STOPS),
                  'checkpoint': 'after the first Sarvam model finishes its probe and 10 episodes, if its spend is above %.1f x its '
                                'estimate the run pauses and the owner decides' % CHECKPOINT_FACTOR,
                  'integrity': 'the first scored episode the checker finds infeasible, not replayable or leaking stops the whole run',
                  'harness_loss_limit': HARNESS_LOSS_LIMIT},
        'spend': {'currency': 'INR', 'rule': 'the INR 10000 total across all runs, committed ledger config/sarvam_total_ledger.jsonl',
                  'expected_sarvam_inr': round(expected_sarvam_inr, 1), 'allowance_inr': allowance,
                  'ledger_total_at_plan_inr': ledger_total_at_plan_inr,
                  'run_cap': 'no limit of the run\'s own (the owner removed the INR 200 limit on 2026-12-30): the run may spend until the committed ledger '
                             'holds INR 10000, the total across all runs; allowance_inr is what was left of it when the plan was made, and the start is the '
                             'recorded ledger_total_at_plan_inr, so a crash and restart forgive nothing. There is no limit of one episode either (the owner removed '
                             'the INR 10 limit on 2026-12-31); an episode ends at its request count, and the run pauses if the first Sarvam model costs over 1.5 x its estimate',
                  'openrouter': 'free-tier models only, USD 0 ceiling, through the existing adapter'},
        'rule': {'alpha': ALPHA_FLAG, 'seed': SEED, 'exact_limit': EXACT_LIMIT, 'resamples': RESAMPLES, 'min_cells': MIN_CELLS,
                 'paired_metrics': [list(m) for m in PAIRED_METRICS], 'also_screened': [INVALID_ACTIONS, 'completed episodes (one-sided Fisher)'],
                 'verdicts': ['invalid', 'incomplete', 'flagged', 'consistent']},
        'estimate': estimate, 'limits_of_two_repeats': limits,
        'inputs': {'eval19_5_reference_sha256': reference_sha256, 'dry_run_sha256': dry_run_sha256},
        # the code that judges, spends and starts the run, and the price table the estimate used: the launch check recomputes these, so
        # changing any of them after the plan was committed (or after the owner's go) stops the run until a new plan is committed
        'bound': {'rule_files_sha256': dict(rule_files_sha256 or {}), 'price_table_sha256': price_table_sha256},
    }
    if follow_up is not None:                      # absent on the first plan, so its bytes do not change
        plan['follow_up'] = dict(follow_up)
    if addendum is not None:                       # the Gemma 4 / DeepSeek 1214 plan: why these models, and what is estimated
        plan['addendum'] = dict(addendum)
    plan['plan_sha256'] = plan_hash(plan)
    return plan


# ============================================================================ how often the rule cries wolf
def split_half_flag_rate(ref_rows, trials=200, seed=SEED):
    """Empirical false-alarm rate of `decide` on data where nothing differs: the reference's own episodes are split at random, one
    episode of each (model, fixture) repeat pair to each side, and the rule is run on the two halves. Both halves are the same loop,
    so every `flagged` is a false alarm. Returns {'trials', 'flagged', 'rate', 'by_screen'} and is deterministic for a seed."""
    rng = random.Random(seed)
    pairs = {}
    for r in ref_rows:
        pairs.setdefault((r['model'], r['fixture_id']), []).append(r)
    flagged, by_screen, used = 0, {}, 0
    for _ in range(trials):
        a, b = [], []
        for rows in pairs.values():
            rows = list(rows)
            rng.shuffle(rows)
            if len(rows) >= 2:
                a.append(rows[0])
                b.append(dict(rows[1], zero_quantity_accepted=0))
        res = decide(a, b)
        if res['verdict'] == 'incomplete':
            continue
        used += 1
        if res['verdict'] == 'flagged':
            flagged += 1
            for line in res['reasons']:
                key = line.split(':')[0]
                by_screen[key] = by_screen.get(key, 0) + 1
    return {'trials': used, 'flagged': flagged, 'rate': round(flagged / used, 3) if used else None, 'by_screen': by_screen}
