"""Build `evidence/harness-bare-check/plan.json` from the committed eval19-5 reference table and the committed mocked dry run.
Pure arithmetic over committed files plus the pinned Sarvam price table: no model call, no network, no key.

    PYTHONPATH=src python scripts/harness_bare_plan.py --write evidence/harness-bare-check/plan.json
"""
import argparse
import hashlib
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import sarvam_adapter_v2 as sa  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
BOUND_FILES = gate.BOUND_FILES
FREE_REF_MODELS = tuple(m['id'] for m in bc.MODELS if m['provider'] == 'openrouter' and m['id'] != 'prime-intellect/intellect-4:free')
REFERENCE, DRY_RUN, PLAN = CHECK / 'eval19_5_reference.json', CHECK / 'dry_run.json', CHECK / 'plan.json'
FOLLOW_UP_PLAN = CHECK / 'plan_followup_1.json'
FIRST_RUN = {'run_id': '3ed5391d2b8b', 'plan_sha256': '1f797458e1dab035c6828c141a083d1cc516b28817a7e655ff86d047a02ddd08'}
# the committed dry run has no entry for Flint v1.1; its request bytes are the same as Flint v1.0's (same provider, same Pi, same prompt): an ESTIMATE
DRY_RUN_STAND_IN = {'recursive/flint-v1.1:free': 'recursive/flint-v1.0:free',
                    # the Sarvam models run through the same Pi, shim and prompt: the request bytes of DeepSeek 1017 stand in for the two new models (an ESTIMATE)
                    'deepseekv4.1-flash-1214': 'deepseekv4.1-flash-1017', 'gemma4': 'deepseekv4.1-flash-1017'}
# the eval19-5 rows whose calls and tokens stand in for a model with none: 1214 is the next checkpoint of 1017 (same API, limits and price); Gemma 4 has no
# predecessor, so the three Sarvam models' rows are pooled. An ESTIMATE: the real call and token counts are what the run finds out.
REF_STAND_IN = {'deepseekv4.1-flash-1214': ('deepseekv4.1-flash-1017',), 'gemma4': ('sarvam-105b', 'glm5.3-flash', 'deepseekv4.1-flash-1017')}
GEMMA_DEEPSEEK_PLAN = CHECK / 'plan_gemma_deepseek_1.json'
GEMMA_PLAN = CHECK / 'plan_gemma_1.json'
GEMMA_RUN = {'run_id': '2a117dd1ddcb', 'plan_sha256': '4c0df0ce107c5c73b222318624356e8187834f52553af80bcbbf550bac8ee154'}
# the one measurement of Gemma 4 on Pi bare: its probe (a 5-day episode) cost INR 7.97 in 21 requests before the old INR 10 limit stopped it, a LOWER BOUND;
# the borrowed-counts estimate for that probe was about INR 4.3. The estimate is scaled by that ratio (an ESTIMATE, not a measurement of the full set).
GEMMA_MEASURED_PROBE_INR = 7.97
GEMMA_CALIBRATION_NOTE = 'scaled by the measured Gemma probe (INR 7.97, a lower bound) over its borrowed-counts estimate'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reference_rows():
    """Reference rows in the shape `decide` wants (a missing count is 0)."""
    out = []
    for r in json.loads(REFERENCE.read_text())['rows']:
        out.append(dict(r, leaks=r['leaks'] or 0, invalid_actions=r['invalid_actions'] or 0))
    return out


def estimate(models=None):
    models = bc.MODELS if models is None else models
    ref = json.loads(REFERENCE.read_text())['rows']
    dry = {(e['model'], e['fixture_id']): e for e in json.loads(DRY_RUN.read_text())['episodes']}
    rows, per_model = [], {}
    has_ref = {r['model'] for r in ref}
    for m in models:
        cells = {}
        for f in bc.FIXTURES:
            if m['id'] in has_ref:
                rs = [r for r in ref if r['model'] == m['id'] and r['fixture_id'] == f]
            elif m['id'] in REF_STAND_IN:
                rs = [r for r in ref if r['model'] in REF_STAND_IN[m['id']] and r['fixture_id'] == f]
            else:       # no eval19-5 rows (Intellect 4): borrow the other free models' calls and tokens for this fixture; free, so only the call count matters. An ESTIMATE
                rs = [r for r in ref if r['fixture_id'] == f and r['model'] in FREE_REF_MODELS]
            d = dry[(DRY_RUN_STAND_IN.get(m['id'], m['id']), f)]
            cells[f] = {'ref': rs, 'bytes': d['request_bytes']}
        ratio = bc.calibrate_bytes_per_token({f: c['bytes'][0] for f, c in cells.items()},
                                             {f: statistics.mean(r['first_call_prompt_tokens'] for r in c['ref']) for f, c in cells.items()})
        total = {'probe': 0.0, 'full': 0.0, 'pt_pi': 0.0, 'pt_ref': 0.0, 'calls_pi': 0.0}
        for f, c in cells.items():
            calls = statistics.mean(r['calls'] for r in c['ref'])
            n = max(1, round(calls))
            per_call_ct = statistics.mean(r['completion_tokens'] for r in c['ref']) / calls
            pt_pi = bc.project_prompt_bytes(c['bytes'], n) / ratio
            ct = per_call_ct * n
            inr = sa.price_inr(m['id'], pt_pi, ct) if m['provider'] == 'sarvam' else 0.0
            ref_pt = statistics.mean(r['prompt_tokens'] for r in c['ref'])
            ref_inr = statistics.mean((r['inr'] or 0) for r in c['ref']) if m['id'] in has_ref else None
            rows.append({'model': m['id'], 'fixture_id': f, 'calls': n, 'prompt_tokens_pi_est': round(pt_pi), 'prompt_tokens_ref': round(ref_pt),
                         'completion_tokens_est': round(ct), 'inr_pi_est': round(inr, 3), 'inr_ref': None if ref_inr is None else round(ref_inr, 3),
                         'reference': 'eval19-5' if m['id'] in has_ref else (
                             'none: calls and tokens borrowed from %s (estimate)' % ', '.join(REF_STAND_IN[m['id']]) if m['id'] in REF_STAND_IN
                             else 'none: calls and tokens borrowed from the other free models (estimate)')})
            if f == bc.PROBE_FIXTURE:
                total['probe'] += inr
            total['full'] += inr * bc.REPEATS
            total['pt_pi'] += pt_pi * bc.REPEATS
            total['pt_ref'] += ref_pt * bc.REPEATS
            total['calls_pi'] += n * bc.REPEATS
        per_model[m['id']] = {'provider': m['provider'], 'bytes_per_token_est': round(ratio, 3),
                              'inr_probe_est': round(total['probe'], 2), 'inr_full_set_est': round(total['full'], 2),
                              'prompt_tokens_pi_over_reference': round(total['pt_pi'] / total['pt_ref'], 3), 'calls_full_set_est': round(total['calls_pi'])}
    sarvam = [v for v in per_model.values() if v['provider'] == 'sarvam']
    expected = sum(v['inr_probe_est'] + v['inr_full_set_est'] for v in sarvam)
    ref_inr = sum((r['inr'] or 0) for r in ref if r['model'] in has_ref)
    return {'expected_sarvam_inr_probes_plus_full': round(expected, 1), 'eval19_5_measured_sarvam_inr_for_its_60_episodes': round(ref_inr, 1),
            'per_model': per_model, 'cells': rows,
            'measured': 'request bytes per step through real Pi and the real shim (dry run); calls, completion tokens and first-call prompt tokens '
                        'per model and fixture from eval19-5; the price table is the pinned one (PROVISIONAL, re-read before the run)',
            'estimated': 'bytes per token (one first request per model and fixture against eval19-5 first-call tokens), the call count of a Pi run '
                         '(taken to equal eval19-5 for the same model and fixture), the growth of later requests (from a scripted policy, not a model)',
            'not_known': 'whether Pi bare makes the same number of calls as the eval19-5 loop; this run is what finds out. Reasoning tokens are '
                         'billed as output on Sarvam and are inside the eval19-5 completion counts'}


def limits(ref, models=None):
    ids = {m['id'] for m in (bc.MODELS if models is None else models)}
    ref = [r for r in ref if r['model'] in ids]           # only the models that are in this run and have eval19-5 rows are compared
    if not ref:                      # the follow-up: no model of the plan has eval19-5 rows, so nothing is compared
        return {'compared_models': [], 'cells_with_a_scored_reference_episode': 0,
                'not_compared': sorted(ids), 'reading': 'No model of this plan has eval19-5 rows (they are new models), so nothing is compared with the old '
                'harness and the rule cannot give a verdict other than `incomplete`. The records are a first look: integrity (checker, replay, leaks) '
                'and what each model did with Pi bare.'}
    n = len(ref)
    cells = len({(r['model'], r['fixture_id']) for r in ref if r['scored']})
    out = {'cells_with_a_scored_reference_episode': cells, 'compared_models': sorted({r['model'] for r in ref}),
           'not_compared': 'prime-intellect/intellect-4:free has no eval19-5 rows; it is run and checked (integrity, probe) but not compared with the old harness',
           'completion_screen': {'n_pi': n, 'n_reference': n, 'reference_rate_used': 0.98,
                                 'smallest_detectable_drop_in_completion_rate': bc.fisher_detectable_drop(n, n, 0.98)},
           'paired_screens_smallest_detectable_mean_shift': {}, 'split_half_false_alarm': bc.split_half_flag_rate(ref)}
    for m in [k for k, _ in bc.PAIRED_METRICS] + [bc.INVALID_ACTIONS]:
        sd = bc.within_cell_sd(ref, m)
        out['paired_screens_smallest_detectable_mean_shift'][m] = {'within_cell_sd_relative': round(sd, 3),
                                                                   'detectable_relative_shift': round(bc.detectable_shift(sd, cells), 3)}
    out['reading'] = ('Shifts are in units of the reference mean size of that metric on that fixture (at least 1). A true mean shift smaller than '
                      'the listed value is not reliably detected by 50 against 50 episodes. They are floors: they leave out real differences '
                      'between the two loops for particular models or fixtures. A single model or a single fixture has 2 episodes per side and '
                      'nothing can be said about it. The false-alarm rate is measured by splitting eval19-5 into two halves of the same loop.')
    return out


def build(ledger_total=None, follow_up=False, gemma_deepseek=False, gemma_only=False):
    """`ledger_total` is the committed ledger total the plan is made from; left out it is the ledger of today. A test that rebuilds a committed
    plan passes the plan's own recorded total, because the ledger moves on after a plan is made."""
    ref = reference_rows()
    models = bc.GEMMA_ONLY_MODELS if gemma_only else bc.GEMMA_DEEPSEEK_MODELS if gemma_deepseek else bc.FOLLOW_UP_MODELS if follow_up else bc.MODELS
    est = estimate(models)
    extra = {}
    if gemma_only:
        pm = est['per_model']['gemma4']
        factor = round(GEMMA_MEASURED_PROBE_INR / pm['inr_probe_est'], 3)
        pm['borrowed_counts_inr_probe_est'], pm['borrowed_counts_inr_full_set_est'] = pm['inr_probe_est'], pm['inr_full_set_est']
        pm['inr_probe_est'], pm['inr_full_set_est'] = round(pm['inr_probe_est'] * factor, 2), round(pm['inr_full_set_est'] * factor, 2)
        pm['calibration'] = {'factor': factor, 'note': GEMMA_CALIBRATION_NOTE, 'range_guess_inr': '85 to 250 (a 10-day episode may cost INR 10 to 25: the probe reached INR 7.97 in a 5-day episode)'}
        est['expected_sarvam_inr_probes_plus_full'] = round(pm['inr_probe_est'] + pm['inr_full_set_est'], 1)
    if gemma_only:
        extra = {'models': models, 'addendum': {
            'of_run': GEMMA_RUN['run_id'], 'of_plan_sha256': GEMMA_RUN['plan_sha256'],
            'why': 'Gemma 4 alone, again. In run 2a117dd1ddcb its probe stopped after INR 7.97 and 21 requests because the next call could pass the INR 10 limit of one episode, so '
                   'Gemma 4 was not tested (not failed). The owner removed that limit on 2026-12-31 and said yes to Gemma 4 after the manager test. Not compared with the '
                   'old harness (no eval19-5 rows); a first look at one model. DeepSeek 1214 finished in that run and is not repeated.',
            'sarvam_prices_read': 'docs.sarvam.ai/api/getting-started/pricing, stored copy of 2026-12-31 (gemma4 INR 35 input, 10 cached, 90 output per 1M, excluding GST, PROVISIONAL; re-read before the run)',
            'cost_note': 'the estimate is NOT a measurement of the full set: Gemma 4 costs about 2.4 times DeepSeek 1214 per token and its probe made more requests than 1214 did; '
                         'the run pauses (checkpoint) if it costs over 1.5 times the estimate'}}
    if gemma_deepseek:
        extra = {'models': models, 'addendum': {
            'of_run': FIRST_RUN['run_id'], 'of_plan_sha256': FIRST_RUN['plan_sha256'],
            'why': 'the owner asked (2026-12-31) for Gemma 4 and the DeepSeek 1214 checkpoint on the new harness. DeepSeek 1214 replaces 1017 in future runs; '
                   'Gemma 4 runs on Sarvam as `gemma4` (the free OpenRouter route was rate-limited in November). Neither has eval19-5 rows, so nothing is '
                   'compared with the old harness: a first look at two models. The first run\'s verdict stays `incomplete`.',
            'sarvam_prices_read': 'docs.sarvam.ai/api/getting-started/pricing, stored copy of 2026-12-31 (PROVISIONAL, excluding GST; re-read before the go)',
            'reasoning_note': 'DeepSeek 1214 reasons by default (effort high) and its reasoning tokens count toward max_tokens; the harness sends 8192, as for 1017, '
                              'so a reply can again be cut with empty content (two 1017 episodes were). Gemma 4 does not reason unless asked.'}}
    if follow_up:
        extra = {'models': models, 'follow_up': {
            'of_run': FIRST_RUN['run_id'], 'of_plan_sha256': FIRST_RUN['plan_sha256'],
            'why': 'the first run did not test these models: Intellect 4 was rate-limited (HTTP 429), Flint v1.0 was gone from the free list (HTTP 404); '
                   'Flint v1.1 is used by its exact id. Neither has eval19-5 rows, so this run is a first look at two new models and cannot lift the '
                   'first run\'s comparable cells; the first run\'s verdict stays `incomplete`.'}}
    return bc.build_plan(expected_sarvam_inr=est['expected_sarvam_inr_probes_plus_full'], estimate=est, reference_sha256=sha(REFERENCE),
                         dry_run_sha256=sha(DRY_RUN), limits=limits(ref, models),
                         rule_files_sha256={f: sha(ROOT / f) for f in BOUND_FILES}, price_table_sha256=sat.price_table_hash(),
                         ledger_total_at_plan_inr=sat.committed_total_spent() if ledger_total is None else ledger_total, **extra)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write')
    ap.add_argument('--follow-up', action='store_true', help='the plan for the models the first run did not test (writes plan_followup_1.json)')
    ap.add_argument('--gemma-only', action='store_true', help='the plan for Gemma 4 alone (writes plan_gemma_1.json)')
    ap.add_argument('--gemma-deepseek', action='store_true', help='the plan for Gemma 4 and DeepSeek 1214 (writes plan_gemma_deepseek_1.json)')
    a = ap.parse_args()
    plan = build(follow_up=a.follow_up, gemma_deepseek=a.gemma_deepseek, gemma_only=a.gemma_only)
    text = json.dumps(plan, indent=1, sort_keys=True) + '\n'
    if a.write:
        Path(a.write).write_text(text)
    e = plan['estimate']
    print('expected Sarvam INR (probes + full set):', e['expected_sarvam_inr_probes_plus_full'], 'allowance:', plan['spend']['allowance_inr'],
          'eval19-5 measured:', e['eval19_5_measured_sarvam_inr_for_its_60_episodes'])
    for k, v in e['per_model'].items():
        print(' ', k, v)


if __name__ == '__main__':
    main()
