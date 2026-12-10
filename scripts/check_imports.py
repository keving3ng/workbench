#!/usr/bin/env python3
"""Import-boundary check for workbench/; runs first in `npm test`.

Enforces (no baseline): imports only at module top level, and no module that store.py imports
(directly or transitively) may import store. Ruff findings are ratcheted by
`python3 tools/slopkit/slop.py check` against slop-baseline.json.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'workbench'
IMPORT_GUIDANCE = "import errors from workbench/errors.py; store's submodules must not depend on store"

def nested_imports(tree: ast.AST) -> list[int]:
    """Line numbers of import statements inside a function or class body."""
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for child in ast.walk(node):
            if child is not node and isinstance(child, (ast.Import, ast.ImportFrom)):
                lines.append(child.lineno)
    return sorted(set(lines))


def package_imports(tree: ast.AST) -> set[str]:
    """Sibling workbench modules a module imports with `from workbench.x import` or `from workbench import x`."""
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level != 0:
            continue
        if node.module == PACKAGE.name:
            names.update(alias.name for alias in node.names)
        elif node.module and node.module.startswith(PACKAGE.name + '.'):
            names.add(node.module.split('.')[1])
    return names


def store_dependencies(trees: dict[str, ast.AST]) -> set[str]:
    """Every workbench module store.py imports, directly or through another module."""
    seen, pending = set(), list(package_imports(trees['store']))
    while pending:
        name = pending.pop()
        if name in seen or name not in trees:
            continue
        seen.add(name)
        pending.extend(package_imports(trees[name]))
    seen.discard('store')
    return seen


def import_boundary_problems() -> list[str]:
    trees = {
        path.stem: ast.parse(path.read_text(encoding='utf-8'), str(path))
        for path in sorted(PACKAGE.glob('*.py'))
    }
    problems = []
    for name, tree in trees.items():
        for line in nested_imports(tree):
            problems.append(
                f'workbench/{name}.py:{line}: import inside a function or class. '
                f'Fix: move it to the top of the module; {IMPORT_GUIDANCE}'
            )
    for name in sorted(store_dependencies(trees)):
        if 'store' in package_imports(trees[name]):
            problems.append(
                f'workbench/{name}.py imports store, but store.py imports {name} (cycle). '
                f'Fix: {IMPORT_GUIDANCE}'
            )
    return problems


def main() -> int:
    problems = import_boundary_problems()
    for problem in problems:
        print('check_imports:', problem, file=sys.stderr)
    if problems:
        return 1
    print('check_imports: no nested imports, no store cycles')
    return 0


if __name__ == '__main__':
    sys.exit(main())
