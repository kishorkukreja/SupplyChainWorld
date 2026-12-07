"""Turn a `test_value_probe.py` result into per-test verdicts (report tool, not part of the suite).

For each candidate test T, over the mutants planted on lines T covers:
  sampled   = mutants on a line T covers
  kills     = of those, mutants T fails on
  unique    = kills that no non-candidate test kills (T is the only guard for that bug)
Verdict
  KEEP-unique        unique >= 1: names the bug (file:line, kind)
  KEEP-thin-sample   fewer than MIN_SAMPLED mutants on its lines: not enough evidence to delete
  NO-UNIQUE-CATCH    >= MIN_SAMPLED mutants sampled, unique == 0: nothing it catches is missed by the rest of the suite
Usage: python scripts/test_value_report.py probe.json [--min-sampled 3] [--json out.json]
"""
import argparse
import collections
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def source_line(rel, line):
    try:
        return (ROOT / rel).read_text().splitlines()[line - 1].strip()
    except (OSError, IndexError):
        return ''


def verdicts(result, min_sampled):
    rows = collections.defaultdict(lambda: {'sampled': 0, 'kills': 0, 'unique': [], 'covered_by_others': 0})
    for m in result['mutants']:
        for t in m['candidates_covering']:
            r = rows[t]
            r['sampled'] += 1
            if t in m['killed_by_candidates']:
                r['kills'] += 1
                if m.get('killed_by_others') is False:
                    r['unique'].append(f"{m['file'].split('/')[-1]}:{m['line']} {m['kind']}  `{source_line(m['file'], m['line'])[:70]}`")
                else:
                    r['covered_by_others'] += 1
    out = {}
    for t, r in rows.items():
        if r['unique']:
            v = 'KEEP-unique'
        elif r['sampled'] < min_sampled:
            v = 'KEEP-thin-sample'
        else:
            v = 'NO-UNIQUE-CATCH'
        out[t] = dict(r, verdict=v)
    for t in result.get('no_source_coverage', []):
        out[t] = {'sampled': 0, 'kills': 0, 'unique': [], 'covered_by_others': 0, 'verdict': 'KEEP-no-source-coverage'}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('probe_json')
    ap.add_argument('--min-sampled', type=int, default=3)
    ap.add_argument('--json')
    a = ap.parse_args()
    result = json.loads(Path(a.probe_json).read_text())
    v = verdicts(result, a.min_sampled)
    counts = collections.Counter(x['verdict'] for x in v.values())
    muts = result['mutants']
    killed_any = sum(1 for m in muts if m['killed_by_candidates'])
    only_cand = sum(1 for m in muts if m['killed_by_candidates'] and m.get('killed_by_others') is False)
    print('mutants', len(muts), '| killed by some candidate', killed_any, '| killed ONLY by candidates', only_cand)
    print(dict(counts))
    if a.json:
        Path(a.json).write_text(json.dumps(v, indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
