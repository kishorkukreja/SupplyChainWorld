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
from supplychainworld import sarvam_adapter as sa  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
BOUND_FILES = gate.BOUND_FILES
FREE_REF_MODELS = tuple(m['id'] for m in bc.MODELS if m['provider'] == 'openrouter' and m['id'] != 'prime-intellect/intellect-4:free')
REFERENCE, DRY_RUN, PLAN = CHECK / 'eval19_5_reference.json', CHECK / 'dry_run.json', CHECK / 'plan.json'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reference_rows():
    """Reference rows in the shape `decide` wants (a missing count is 0)."""
    out = []
    for r in json.loads(REFERENCE.read_text())['rows']:
        out.append(dict(r, leaks=r['leaks'] or 0, invalid_actions=r['invalid_actions'] or 0))
    return out


def estimate():
    ref = json.loads(REFERENCE.read_text())['rows']
    dry = {(e['model'], e['fixture_id']): e for e in json.loads(DRY_RUN.read_text())['episodes']}
    rows, per_model = [], {}
    has_ref = {r['model'] for r in ref}
    for m in bc.MODELS:
        cells = {}
        for f in bc.FIXTURES:
            if m['id'] in has_ref:
                rs = [r for r in ref if r['model'] == m['id'] and r['fixture_id'] == f]
            else:       # no eval19-5 rows (Intellect 4): borrow the other free models' calls and tokens for this fixture; free, so only the call count matters. An ESTIMATE
                rs = [r for r in ref if r['fixture_id'] == f and r['model'] in FREE_REF_MODELS]
            d = dry[(m['id'], f)]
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
                         'reference': 'eval19-5' if m['id'] in has_ref else 'none: calls and tokens borrowed from the other free models (estimate)'})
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


def limits(ref):
    ids = {m['id'] for m in bc.MODELS}
    ref = [r for r in ref if r['model'] in ids]           # only the models that are in this run and have eval19-5 rows are compared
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


def build(ledger_total=None):
    """`ledger_total` is the committed ledger total the plan is made from; left out it is the ledger of today. A test that rebuilds a committed
    plan passes the plan's own recorded total, because the ledger moves on after a plan is made."""
    ref = reference_rows()
    est = estimate()
    return bc.build_plan(expected_sarvam_inr=est['expected_sarvam_inr_probes_plus_full'], estimate=est, reference_sha256=sha(REFERENCE),
                         dry_run_sha256=sha(DRY_RUN), limits=limits(ref),
                         rule_files_sha256={f: sha(ROOT / f) for f in BOUND_FILES}, price_table_sha256=sat.price_table_hash(), ledger_total_at_plan_inr=sat.committed_total_spent() if ledger_total is None else ledger_total)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write')
    a = ap.parse_args()
    plan = build()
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
