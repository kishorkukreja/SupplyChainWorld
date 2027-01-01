"""Independent re-count of the saved benchmark run 31475b9c972a, from its rows only (standard library only, no model call).

It does not import the run's own analysis code. It reads `evidence/harness-bare-check/runs/<run>/rows.jsonl` and prints the numbers the
review in docs/reviews/s01-benchmark-2-review.md quotes. Usage:  python3 scripts/analysis_s01_run_review.py [run_id]
The bootstrap here uses its own random generator, so its interval is close to, not identical to, the run's own interval."""
import collections
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = '31475b9c972a'   # `main()` takes another run id from the command line
ROWS = ROOT / 'evidence' / 'harness-bare-check' / 'runs' / RUN / 'rows.jsonl'
MODELS = ['nvidia/nemotron-3-ultra-550b-a55b:free', 'glm5.3-flash', 'sarvam-105b', 'deepseekv4.1-flash-1214']
FULL, BARE = 'full_v3', 'pi_bare'
SEED, RESAMPLES = 20261231, 10000
ROW_40 = ('glm5.3-flash', 's09-warned-no-delay-10d', 1)          # the 169-request loop


def load():
    out = [json.loads(line) for line in ROWS.read_text().splitlines() if line.strip()]
    return [r for r in out if r.get('kind') == 'episode']


def cell(r):
    """One cell's numbers. An episode the checker did not score counts as zero on-time-in-full for its own profile (the plan's rule)."""
    g, m = r['row'], r['row'].get('metrics') or {}
    scored = bool(g.get('scored'))
    return {'scored': scored, 'completed': bool(g.get('completed')), 'otif': float(m.get('otif_orders_met', 0)) if scored else 0.0,
            'net_cost': m.get('net_cost'), 'late': m.get('unit_days_late'), 'pw_late': m.get('priority_weighted_unit_days_late'),
            'invalid': g.get('invalid_actions') or 0, 'inr': r.get('inr') or 0.0, 'requests': r.get('requests') or 0,
            'alt': m.get('alternate_spend'), 'exp': m.get('expedite_spend'), 'stop': r.get('stop')}


def mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float('nan')


def pairs(eps, complete_case=False, drop=()):
    by = {(r['model'], r['fixture_id'], r['repeat'], r['arm']): cell(r) for r in eps}
    out = collections.defaultdict(list)
    for (m, f, rep, arm), c in sorted(by.items()):
        if arm != FULL:
            continue
        b = by[(m, f, rep, BARE)]
        if (m, f, rep) in drop or (complete_case and not (c['scored'] and b['scored'])):
            continue
        out[m].append(((f, rep), c['otif'] - b['otif']))
    return out


def pooled(pr):
    per = {m: mean(d for _, d in v) for m, v in pr.items() if v}
    return mean(per.values()), per


def bootstrap(pr, seed=SEED, n=RESAMPLES):
    rng = random.Random(seed)
    diffs = {m: [d for _, d in v] for m, v in pr.items() if v}
    stats = []
    for _ in range(n):
        stats.append(mean(mean(rng.choice(v) for _ in v) for v in diffs.values()))
    stats.sort()
    return stats[int(0.025 * n)], stats[int(0.975 * n) - 1]


def sign_flip_p(pr, n=20000, seed=7):
    """Two-sided paired sign-flip test of the pooled mean difference (each pair's sign is flipped at random)."""
    rng = random.Random(seed)
    diffs = {m: [d for _, d in v] for m, v in pr.items() if v}
    obs = abs(mean(mean(v) for v in diffs.values()))
    hit = 0
    for _ in range(n):
        s = abs(mean(mean(d if rng.random() < 0.5 else -d for d in v) for v in diffs.values()))
        hit += s >= obs - 1e-12
    return (hit + 1) / (n + 1)


def secondary(eps):
    """The same pooled paired difference for the secondary measures (lower is better for all three). Unscored cells are left out here,
    not counted as zero, because a zero cost or lateness would look like a good result."""
    by = {(r['model'], r['fixture_id'], r['repeat'], r['arm']): cell(r) for r in eps}
    print('\n== secondary measures: pooled paired difference (full minus plain Pi; lower is better) ==')
    for key, name in (('net_cost', 'net cost'), ('late', 'unit-days late'), ('pw_late', 'priority-weighted unit-days late')):
        per, allpairs = {}, {}
        for m in MODELS:
            d = []
            for (mm, f, rep, arm), c in sorted(by.items()):
                if mm != m or arm != FULL:
                    continue
                b = by[(m, f, rep, BARE)]
                if c['scored'] and b['scored']:
                    d.append(c[key] - b[key])
            per[m], allpairs[m] = mean(d), [((0, 0), x) for x in d]
        lo, hi = bootstrap(allpairs)
        print('%s: %+.3f  95%% bootstrap [%+.3f, %+.3f] | per model %s | models with full lower: %d of 4' % (
            name, mean(per.values()), lo, hi, {m[:6]: round(v, 2) for m, v in per.items()}, sum(v < 0 for v in per.values())))


def glm_cells(eps):
    print('\n== glm5.3-flash, every paired cell: OTIF, net cost, unit-days late, expedite/alternate spend, requests ==')
    by = {(r['model'], r['fixture_id'], r['repeat'], r['arm']): cell(r) for r in eps}
    for (m, f, rep, arm), c in sorted(by.items()):
        if m == 'glm5.3-flash' and arm == FULL:
            b = by[(m, f, rep, BARE)]
            print('%-26s rep%s  plain: otif %d cost %s late %s alt %s exp %s req %d | full: otif %d cost %s late %s alt %s exp %s req %d' % (
                f, rep, b['otif'], b['net_cost'], b['late'], b['alt'], b['exp'], b['requests'], c['otif'], c['net_cost'], c['late'], c['alt'], c['exp'], c['requests']))


def main():
    global ROWS
    if len(sys.argv) > 1:
        ROWS = ROOT / 'evidence' / 'harness-bare-check' / 'runs' / sys.argv[1] / 'rows.jsonl'
    eps = load()
    print('episodes', len(eps), 'run', RUN)
    by = collections.defaultdict(list)
    for r in eps:
        by[(r['model'], r['arm'])].append((r, cell(r)))
    print('\n== per model and profile (unscored = zero OTIF) ==')
    print('%-40s %-8s %3s %4s %6s %8s %7s %7s %5s %7s %6s' % ('model', 'profile', 'n', 'done', 'OTIF', 'netcost', 'late', 'pwlate', 'inval', 'INR', 'reqs'))
    for m in MODELS:
        for arm in (BARE, FULL):
            cs = [c for _, c in by[(m, arm)]]
            sc = [c for c in cs if c['scored']]
            print('%-40s %-8s %3d %4d %6.3f %8.2f %7.2f %7.2f %5d %7.1f %6d' % (m, arm, len(cs), sum(c['completed'] for c in cs), mean(c['otif'] for c in cs),
                  mean(c['net_cost'] for c in sc), mean(c['late'] for c in sc), mean(c['pw_late'] for c in sc), sum(c['invalid'] for c in cs),
                  sum(c['inr'] for c in cs), sum(c['requests'] for c in cs)))
    total_inr = sum(cell(r)['inr'] for r in eps)
    print('episode INR total %.2f' % total_inr)

    print('\n== pooled paired difference (full minus plain Pi), on-time-in-full ==')
    for label, kw in (('all 60 pairs per the missing-cell rule', {}), ('without row 40 (glm warned-no-delay-10d repeat 1)', {'drop': {ROW_40}}),
                      ('complete cases only', {'complete_case': True})):
        pr = pairs(eps, **kw)
        est, per = pooled(pr)
        lo, hi = bootstrap(pr)
        print('%s: %+.4f  95%% bootstrap [%+.4f, %+.4f]  sign-flip p=%.3f  pairs/model %s' % (label, est, lo, hi, sign_flip_p(pr), {m[:8]: len(v) for m, v in pr.items()}))
        for m, v in per.items():
            print('     %-40s %+.4f' % (m, v))

    print('\n== per fixture: mean OTIF difference (full minus plain Pi) ==')
    pr = pairs(eps)
    fx = collections.defaultdict(lambda: collections.defaultdict(list))
    for m, v in pr.items():
        for (f, rep), d in v:
            fx[f][m].append(d)
    print('%-28s' % 'fixture' + ''.join('%14s' % m[:12] for m in MODELS) + '%9s' % 'pooled')
    for f in sorted(fx):
        per = [mean(fx[f][m]) for m in MODELS]
        print('%-28s' % f + ''.join('%+14.2f' % p for p in per) + '%+9.3f' % mean(per))

    print('\n== cells where the two profiles differ on OTIF ==')
    cells = {(r['model'], r['fixture_id'], r['repeat'], r['arm']): (r, cell(r)) for r in eps}
    win = collections.Counter()
    for (m, f, rep, arm), (r, c) in sorted(cells.items()):
        if arm != FULL:
            continue
        b = cells[(m, f, rep, BARE)][1]
        if c['otif'] != b['otif']:
            win[(m, 'full better' if c['otif'] > b['otif'] else 'plain better')] += 1
    for k, v in sorted(win.items()):
        print(k, v)

    print('\n== episodes that did not finish or hit a stop ==')
    for i, r in enumerate(eps):
        c = cell(r)
        if c['stop'] or not c['scored'] or not c['completed']:
            print('episode %d: %s %s %s rep %s | requests %d INR %.2f | completed %s scored %s | %s' % (i + 1, r['model'][:14], r['arm'], r['fixture_id'], r['repeat'],
                  c['requests'], c['inr'], c['completed'], c['scored'], c['stop']))

    secondary(eps)
    glm_cells(eps)
    print('\n== request count per episode: the highest ten ==')
    hi = sorted(((cell(r)['requests'], r['model'][:14], r['arm'], r['fixture_id'], r['repeat']) for r in eps), reverse=True)[:10]
    for h in hi:
        print(h)


if __name__ == '__main__':
    main()
