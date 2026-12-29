"""Test value probe: does a candidate test catch any bug that the rest of the suite does not?

Report tool, not part of the suite. It builds on `mutation_probe.py` (same mutations, same in-place edit and restore).

Question asked for each candidate test T: plant small bugs (mutants) on the source lines T covers; for each mutant that T
kills, do other tests (the non-candidates) kill it too?
  * T kills a mutant that no non-candidate test kills  -> T is the only guard for that bug. Keep it.
  * T kills mutants, but the rest of the suite always kills them too -> T adds nothing on this sample.
  * T kills nothing on the sample                       -> T caught none of the bugs planted on its own lines.
The check is a sample (`--per-test` mutants per candidate, shared across candidates), so "adds nothing" is evidence for
a manual read, not proof.

Steps
  1. `pytest --cov=supplychainworld --cov-context=test` writes `.coverage` (once).
  2. `python scripts/test_value_probe.py --candidates ids.txt --out out.json`   (ids.txt: one pytest node id per line)

Nothing here calls a model or the network. Source files are always restored (also on SIGTERM / Ctrl-C).
"""
import argparse
import ast
import atexit
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mutation_probe as mp  # noqa: E402

ROOT = mp.ROOT
SRC = ROOT / 'src' / 'supplychainworld'
BACKUPS = {}


def restore_all(*_):
    for path, text in list(BACKUPS.items()):
        Path(path).write_text(text)
    BACKUPS.clear()


atexit.register(restore_all)
for _sig in (signal.SIGTERM, signal.SIGINT):
    signal.signal(_sig, lambda *a: (restore_all(), sys.exit(130)))


def env():
    return dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONHASHSEED='0', SCW_HYPOTHESIS_PROFILE='ci-noshrink',
                PYTHONPATH=os.pathsep.join([str(ROOT / 'src'), str(ROOT / 'scripts')]))


def run_ids(nodeids, timeout, stop_first):
    """Run these test ids in one pytest process. Returns (failed_or_errored_ids, seconds, timed_out)."""
    cmd = [sys.executable, '-m', 'pytest', '-q', '--tb=no', '-rfE', '-p', 'no:cacheprovider', '-p', 'mutation_plugin']
    if stop_first:
        cmd.append('-x')
    cmd += nodeids
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=ROOT, env=env(), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ['TIMEOUT'], time.time() - t0, True
    failed = sorted(set(re.findall(r'^(?:FAILED|ERROR) (\S+?)(?: - .*)?$', p.stdout, flags=re.M)))
    if p.returncode not in (0, 5) and not failed:
        failed = ['UNNAMED_ERROR(exit %d)' % p.returncode]
    return failed, time.time() - t0, False


def run_grouped(nodeids, workers, timeout, stop_first):
    """Group ids by test file, run the files `workers` at a time. Returns (all failed ids, seconds)."""
    groups = {}
    for n in nodeids:
        groups.setdefault(n.split('::')[0], []).append(n)
    t0 = time.time()
    failed = []
    if not groups:
        return failed, 0.0
    with ThreadPoolExecutor(workers) as ex:
        for res in ex.map(lambda ids: run_ids(ids, timeout, stop_first), groups.values()):
            failed += res[0]
    return failed, time.time() - t0


def per_test_lines(coverage_path):
    """{module relpath: {line: [test ids]}} read from the coverage contexts."""
    import coverage
    c = coverage.Coverage(data_file=str(coverage_path))
    c.load()
    d = c.get_data()
    out = {}
    for f in d.measured_files():
        if '/src/supplychainworld/' not in f or f.endswith('__init__.py'):
            continue
        rel = str(Path(f).resolve().relative_to(ROOT))
        out[rel] = {ln: sorted({x.split('|')[0] for x in cs if x}) for ln, cs in d.contexts_by_lineno(f).items()}
    return out


def pick_mutants(cands, cov, per_test, max_mutants, rnd):
    """Greedy: give every candidate about `per_test` mutants on lines it covers, sharing mutants between candidates."""
    site_cache = {}

    def sites_of(rel):
        if rel not in site_cache:
            tree = ast.parse((ROOT / rel).read_text())
            site_cache[rel] = [(k, n, ln) for k, n, ln in mp.sites(tree)]
        return site_cache[rel]

    pool = {}      # (rel, line, col, kind) -> True
    cand_lines = {c: {(rel, ln) for rel, m in cov.items() for ln, ts in m.items() if c in ts} for c in cands}
    order = list(cands)
    rnd.shuffle(order)
    for c in order:
        lines = cand_lines[c]
        have = sum(1 for (rel, ln, col, kind) in pool if (rel, ln) in lines)
        if have >= per_test or len(pool) >= max_mutants:
            continue
        options = []
        for rel in {r for r, _ in lines}:
            for kind, node, ln in sites_of(rel):
                key = (rel, ln, getattr(node, 'col_offset', None), kind)
                if (rel, ln) in lines and key not in pool:
                    options.append(key)
        rnd.shuffle(options)
        for key in options[:per_test - have]:
            if len(pool) >= max_mutants:
                break
            pool[key] = True
    return sorted(pool), cand_lines


def pick_per_module(cands, cov, per_module, rnd):
    """Family mode: for every source module any candidate touches, sample `per_module` mutants on lines a candidate covers."""
    cset = set(cands)
    cand_lines = {c: set() for c in cands}
    by_mod = {}
    for rel, m in cov.items():
        for ln, ts in m.items():
            hit = [t for t in ts if t in cset]
            for t in hit:
                cand_lines[t].add((rel, ln))
            if hit:
                by_mod.setdefault(rel, set()).add(ln)
    pool = []
    for rel in sorted(by_mod):
        tree = ast.parse((ROOT / rel).read_text())
        options = [(rel, ln, getattr(node, 'col_offset', None), kind) for kind, node, ln in mp.sites(tree) if ln in by_mod[rel]]
        rnd.shuffle(options)
        pool += options[:per_module]
    return sorted(pool), cand_lines


def mutate_file(rel, line, col, kind):
    """Context: apply one mutant by exact site; returns an undo function. Source is restored by the caller."""
    path = ROOT / rel
    original = path.read_text()
    BACKUPS[str(path)] = original
    tree = ast.parse(original)
    for k, node, ln in mp.sites(tree):
        if ln == line and k == kind and getattr(node, 'col_offset', None) == col:
            mp.apply(k, node)
            path.write_text(ast.unparse(tree) + '\n')
            return
    raise SystemExit(f'site not found: {rel}:{line}:{col} {kind}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--candidates', required=True)
    ap.add_argument('--coverage', default=str(ROOT / '.coverage'))
    ap.add_argument('--per-test', type=int, default=4)
    ap.add_argument('--per-module', type=int, default=0,
                    help='if set: sample this many mutants per source module among lines any candidate covers (family mode)')
    ap.add_argument('--max-mutants', type=int, default=120)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--timeout', type=int, default=400)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()

    cands = [x.strip() for x in Path(a.candidates).read_text().splitlines() if x.strip()]
    cov = per_test_lines(a.coverage)
    covered_ids = {t for m in cov.values() for ts in m.values() for t in ts}
    unknown = [c for c in cands if c not in covered_ids]
    cands = [c for c in cands if c in covered_ids]
    rnd = random.Random(a.seed)
    if a.per_module:
        pool, cand_lines = pick_per_module(cands, cov, a.per_module, rnd)
    else:
        pool, cand_lines = pick_mutants(cands, cov, a.per_test, a.max_mutants, rnd)
    cand_set = set(cands)
    result = {'candidates': len(cands), 'no_source_coverage': unknown, 'mutants_planned': len(pool), 'mutants': [],
              'candidate_lines': {c: len(v) for c, v in cand_lines.items()}}
    print('candidates', len(cands), 'mutants', len(pool), 'no coverage', len(unknown), flush=True)
    # Baseline: the reformatted (unparsed) file must pass the tests that will be run on it. Failures here are ignored later.
    ignore = set()
    for rel in sorted({r for r, *_ in pool}):
        ids = sorted({t for (r, ln, c, k) in pool if r == rel for t in cov[rel][ln]})
        path = ROOT / rel
        BACKUPS[str(path)] = path.read_text()
        try:
            path.write_text(ast.unparse(ast.parse(path.read_text())) + '\n')
            failed, _ = run_grouped(ids, a.workers, a.timeout * 2, stop_first=False)
        finally:
            restore_all()
        if any(x.startswith(('UNNAMED_ERROR', 'TIMEOUT')) for x in failed):
            raise SystemExit(f'baseline broke for {rel}: {failed[:3]}')
        ignore |= set(failed)
        print('baseline', rel.split('/')[-1], len(ids), 'tests,', len(failed), 'format-sensitive', flush=True)
    result['format_sensitive_ignored'] = sorted(ignore)
    for i, (rel, line, col, kind) in enumerate(pool):
        cov_tests = cov[rel][line]
        mine = [t for t in cov_tests if t in cand_set]
        others = [t for t in cov_tests if t not in cand_set]
        rec = {'file': rel, 'line': line, 'col': col, 'kind': kind, 'candidates_covering': mine,
               'others_covering': len(others)}
        t0 = time.time()
        try:
            mutate_file(rel, line, col, kind)
            killed_c, _ = run_grouped(mine, a.workers, a.timeout, stop_first=False)
            killed_c = [x for x in killed_c if x not in ignore]
            rec['killed_by_candidates'] = sorted(killed_c)
            if killed_c:
                killed_o, _ = run_grouped([t for t in others if t not in ignore], a.workers, a.timeout, stop_first=True)
                rec['killed_by_others'] = bool(killed_o)
                rec['first_other_killer'] = killed_o[0] if killed_o else None
        finally:
            restore_all()
        rec['seconds'] = round(time.time() - t0, 1)
        result['mutants'].append(rec)
        print(i + 1, len(pool), rel.split('/')[-1], line, kind, 'cand-kills=%d' % len(rec['killed_by_candidates']),
              'others-kill=%s' % rec.get('killed_by_others'), rec['seconds'], flush=True)
        Path(a.out).write_text(json.dumps(result, indent=1))
    Path(a.out).write_text(json.dumps(result, indent=1))


if __name__ == '__main__':
    main()
