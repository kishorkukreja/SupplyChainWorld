"""Delete named test methods from test files (one-off helper for the Harden CI pass). Usage: delete_tests.py ids.txt"""
import ast, collections, sys
from pathlib import Path
ids = [l.strip() for l in Path(sys.argv[1]).read_text().splitlines() if l.strip()]
by = collections.defaultdict(list)
for i in ids:
    f, c, m = i.split('::'); by[f].append((c, m))
removed = 0
for f, items in by.items():
    src = Path(f).read_text(); lines = src.splitlines(keepends=True)
    tree = ast.parse(src); kill = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for n in node.body:
                if isinstance(n, ast.FunctionDef) and (node.name, n.name) in items:
                    start = min([n.lineno] + [d.lineno for d in n.decorator_list]) - 1
                    kill.append((start, n.end_lineno))
    assert len(kill) == len(items), (f, len(kill), len(items))
    for s, e in sorted(kill, reverse=True):
        del lines[s:e]
        while s < len(lines) and s > 0 and lines[s-1].strip() == '' and lines[s].strip() == '' :
            del lines[s]
    Path(f).write_text(''.join(lines)); removed += len(kill)
print('removed', removed)
