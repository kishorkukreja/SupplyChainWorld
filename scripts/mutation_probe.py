"""Small mutation-testing probe (report tool, not part of the test suite).

Why this exists: mutmut and cosmic-ray both copy or rewrite the package, which does not fit this repo's layout
(tests import `support`, spawn subprocesses with PYTHONPATH=src, and read committed evidence). This probe changes
one source file in place, runs only the tests that cover the changed line, then restores the file.

Steps
  1. Run the suite once with `pytest --cov=supplychainworld --cov-context=test` to write `.coverage`.
  2. `python scripts/mutation_probe.py src/supplychainworld/dynamic_v7.py --max 60 --seed 1 --out out.json`

For each sampled mutant it records killed / survived / timeout and which tests failed. A baseline pass with an
unchanged-but-reformatted file finds tests that react to formatting only; those get no kill credit.
Nothing here calls a model or the network. The file is always restored, also on Ctrl-C.
"""
import argparse
import ast
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CMP_SWAP = {ast.Lt: ast.GtE, ast.LtE: ast.Gt, ast.Gt: ast.LtE, ast.GtE: ast.Lt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
            ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
BIN_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv, ast.FloorDiv: ast.Mult, ast.Div: ast.Mult,
            ast.Mod: ast.Mult}


def sites(tree):
    """List (kind, node, lineno) for every place we know how to mutate."""
    doc_ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            f = n.body[0]
            if isinstance(f, ast.Expr) and isinstance(f.value, ast.Constant) and isinstance(f.value.value, str):
                doc_ids.add(id(f.value))
    out = []
    for n in ast.walk(tree):
        ln = getattr(n, 'lineno', None)
        if ln is None:
            continue
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in CMP_SWAP:
            out.append(('compare', n, ln))
        elif isinstance(n, ast.BinOp) and type(n.op) in BIN_SWAP:
            out.append(('arith', n, ln))
        elif isinstance(n, ast.BoolOp):
            out.append(('boolop', n, ln))
        elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            out.append(('not', n, ln))
        elif isinstance(n, (ast.If, ast.While, ast.IfExp)):
            out.append(('negate-test', n, ln))
        elif isinstance(n, ast.Constant) and id(n) not in doc_ids:
            if isinstance(n.value, bool):
                out.append(('bool-const', n, ln))
            elif isinstance(n.value, int):
                out.append(('int-const', n, ln))
            elif isinstance(n.value, str) and n.value:
                out.append(('str-const', n, ln))
        elif isinstance(n, ast.Return) and n.value is not None and not (
                isinstance(n.value, ast.Constant) and n.value.value is None):
            out.append(('return-none', n, ln))
    return out


def apply(kind, node):
    """Mutate node in place; return an undo function."""
    if kind == 'compare':
        old = node.ops[0]
        node.ops[0] = CMP_SWAP[type(old)]()
        return lambda: node.ops.__setitem__(0, old)
    if kind == 'arith':
        old = node.op
        node.op = BIN_SWAP[type(old)]()
        return lambda: setattr(node, 'op', old)
    if kind == 'boolop':
        old = node.op
        node.op = ast.Or() if isinstance(old, ast.And) else ast.And()
        return lambda: setattr(node, 'op', old)
    if kind == 'not':
        saved = dict(node.__dict__)
        inner = node.operand
        node.__class__ = type(inner)
        node.__dict__.clear()
        node.__dict__.update(inner.__dict__)

        def undo():
            node.__class__ = ast.UnaryOp
            node.__dict__.clear()
            node.__dict__.update(saved)
        return undo
    if kind == 'negate-test':
        old = node.test
        new = ast.UnaryOp(op=ast.Not(), operand=old)
        ast.copy_location(new, old)
        node.test = new
        return lambda: setattr(node, 'test', old)
    if kind == 'bool-const':
        old = node.value
        node.value = not old
        return lambda: setattr(node, 'value', old)
    if kind == 'int-const':
        old = node.value
        node.value = old + 1
        return lambda: setattr(node, 'value', old)
    if kind == 'str-const':
        old = node.value
        node.value = old + 'XX'
        return lambda: setattr(node, 'value', old)
    if kind == 'return-none':
        old = node.value
        node.value = ast.Constant(value=None)
        return lambda: setattr(node, 'value', old)
    raise ValueError(kind)


def covering_tests(module_path):
    import coverage
    c = coverage.Coverage(data_file=str(ROOT / '.coverage'))
    c.load()
    d = c.get_data()
    key = str(Path(module_path).resolve())
    ctx = d.contexts_by_lineno(key)
    by_line = {}
    for ln, cs in ctx.items():
        by_line[ln] = sorted({x.split('|')[0] for x in cs if x})
    return by_line


def run_group(nodeids, timeout):
    """One test file's covering tests, one process, stop at the first failure."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONHASHSEED='0', SCW_HYPOTHESIS_PROFILE='ci-noshrink',
               PYTHONPATH=os.pathsep.join([str(ROOT / 'src'), str(ROOT / 'scripts')]))
    cmd = [sys.executable, '-m', 'pytest', '-q', '--tb=no', '-rfE', '-x', '-p', 'no:cacheprovider',
           '-p', 'mutation_plugin'] + nodeids
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 'timeout', [], time.time() - t0
    # FAILED = a test failed; ERROR = a test could not start (collection, setUpClass, fixture). Both count as a kill.
    failed = sorted(set(re.findall(r'^(?:FAILED|ERROR) (\S+?)(?: - .*)?$', p.stdout, flags=re.M)))
    if p.returncode not in (0, 5) and not failed:
        failed = ['UNNAMED_ERROR(exit %d)' % p.returncode]
    status = 'killed' if (p.returncode not in (0, 5) or failed) else 'survived'
    return status, failed, time.time() - t0


def run_tests(nodeids, workers, timeout, ignore=()):
    """File-level kill matrix: each file's covering tests run on their own, `workers` files at a time."""
    from concurrent.futures import ThreadPoolExecutor
    groups = {}
    for n in nodeids:
        groups.setdefault(n.split('::')[0], []).append(n)
    t0 = time.time()
    with ThreadPoolExecutor(workers) as ex:
        futs = {f: ex.submit(run_group, ids, timeout) for f, ids in groups.items()}
        res = {f: fu.result() for f, fu in futs.items()}
    killed_files, survived_files, first_failures = [], [], {}
    for f, (st, failed, _) in res.items():
        failed = [x for x in failed if x not in ignore]
        if st == 'timeout' or (st == 'killed' and failed):
            killed_files.append(f)
            first_failures[f] = failed[0] if failed else 'TIMEOUT'
        else:
            survived_files.append(f)
    status = 'killed' if killed_files else 'survived'
    return status, {'killed_files': sorted(killed_files), 'survived_files': sorted(survived_files),
                    'first_failure_per_file': first_failures}, time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('module')
    ap.add_argument('--max', type=int, default=60)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--timeout', type=int, default=400)
    ap.add_argument('--out', required=True)
    ap.add_argument('--only-survivors-of', help='earlier result json: re-run just the mutants that survived there')
    a = ap.parse_args()

    path = (ROOT / a.module).resolve()
    original = path.read_text()
    tree = ast.parse(original)
    by_line = covering_tests(path)
    all_sites = sites(tree)
    rnd = random.Random(a.seed)
    covered = [s for s in all_sites if by_line.get(s[2])]
    uncovered = [s for s in all_sites if not by_line.get(s[2])]
    rnd.shuffle(covered)
    pick = covered[:a.max]
    if a.only_survivors_of:
        # Match the exact AST site (line, column, kind) against ALL current sites, not a prefix of a shuffle.
        prev = json.loads(Path(a.only_survivors_of).read_text())
        if any('col' not in m for m in prev['mutants']):
            raise SystemExit('that result file has no column offsets; re-run the sample with this version first')
        keep = {(m['line'], m['col'], m['kind']) for m in prev['mutants'] if m['status'] == 'survived'}
        pick = [x for x in covered if (x[2], getattr(x[1], 'col_offset', None), x[0]) in keep]
    pick.sort(key=lambda s: s[2])
    result = {'module': a.module, 'sites_total': len(all_sites), 'sites_covered': len(covered),
              'sites_uncovered': len(uncovered), 'sampled': len(pick), 'formatting_sensitive': [], 'mutants': []}
    backup = path.with_suffix('.py.orig')
    shutil.copy(path, backup)
    try:
        # Baseline on the reformatted-but-unchanged file.
        all_ids = sorted({t for ts in by_line.values() for t in ts})
        path.write_text(ast.unparse(tree) + '\n')
        status, info, secs = run_tests(all_ids, a.workers, a.timeout * 3)
        failed = sorted(info['first_failure_per_file'].values())
        result['formatting_sensitive'] = failed
        if any(x.startswith('UNNAMED_ERROR') for x in failed):
            raise SystemExit('baseline run broke before any mutation (collection or setup error): scores would be wrong')
        result['baseline_seconds'] = round(secs, 1)
        print('baseline', status, len(failed), round(secs, 1), flush=True)
        if failed:
            print('formatting-sensitive:', failed, flush=True)
        ignore = set(failed)
        for i, (kind, node, ln) in enumerate(pick):
            tests = [t for t in by_line[ln]]
            undo = apply(kind, node)
            try:
                path.write_text(ast.unparse(tree) + '\n')
                status, info, secs = run_tests(tests, a.workers, a.timeout, ignore)
            finally:
                undo()
            result['mutants'].append({'line': ln, 'col': getattr(node, 'col_offset', None), 'kind': kind, 'status': status, 'tests_run': len(tests),
                                      'seconds': round(secs, 1), **info})
            print(i + 1, len(pick), ln, kind, status, len(tests), round(secs, 1), flush=True)
            Path(a.out).write_text(json.dumps(result, indent=1))
    finally:
        path.write_text(original)
        backup.unlink(missing_ok=True)
    Path(a.out).write_text(json.dumps(result, indent=1))


if __name__ == '__main__':
    main()
