#!/usr/bin/env python3
"""Lint ratchet; runs first in `npm test`.

Runs ruff with an explicit rule set over workbench/, scripts/ and tests/ and compares the
per-file, per-rule counts with scripts/lint_baseline.json. A count above its baseline fails and
prints every finding of that rule in that file with plain fix guidance. Counts may only go down:
when you fix old findings, run `python3 scripts/check_lint.py --update` to lower the baseline
(it refuses to raise a count).

It also enforces the workbench/ import boundaries (no baseline): imports only at module top level,
and no module that store.py imports (directly or transitively) may import store.

Ruff is a dev-only tool (pinned in scripts/requirements-dev.txt), never a runtime dependency.
"""
import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / 'scripts' / 'lint_baseline.json'
REQUIREMENTS = ROOT / 'scripts' / 'requirements-dev.txt'
PATHS = ['workbench', 'scripts', 'tests']
PACKAGE = ROOT / 'workbench'
IMPORT_GUIDANCE = "import errors from workbench/errors.py; store's submodules must not depend on store"
SELECT = 'F,E7,E9,B,BLE,S110,S112,C901'
MAX_COMPLEXITY = 10
INSTALL_HINT = f'python3 -m pip install -r {REQUIREMENTS.relative_to(ROOT)}'

GUIDANCE = {
    'E701': 'put one statement per line; conventions.md: explicit over clever',
    'E702': 'put one statement per line; conventions.md: explicit over clever',
    'E703': 'remove the trailing semicolon',
    'E711': 'compare with None using "is" / "is not"',
    'E712': 'test truthiness directly instead of comparing with True/False',
    'E721': 'use isinstance() for type checks',
    'E722': 'catch the specific exception and surface it; never swallow',
    'E731': 'define a named function with def instead of assigning a lambda',
    'E741': 'rename the variable so it cannot be misread (l, O, I)',
    'BLE001': 'catch the specific exception and surface it; never swallow',
    'S110': 'do not swallow exceptions with pass; handle, log with context, or re-raise',
    'S112': 'do not swallow exceptions with continue; handle, log with context, or re-raise',
    'C901': 'split the function; max 2 nesting levels, early returns (conventions.md)',
    'B904': 'raise ... from err so the cause is kept',
    'B007': 'rename an unused loop variable to _ or use it',
    'B905': 'pass strict= to zip() so length mismatches are visible',
    'B017': 'assert a specific exception type, not Exception',
}
PREFIX_GUIDANCE = {
    'F': 'remove the unused or undefined name; dead code is copied by the next agent',
    'E9': 'fix the syntax or IO error',
    'B': 'fix the likely bug flagged by flake8-bugbear',
}


def guidance(code):
    if code in GUIDANCE:
        return GUIDANCE[code]
    for prefix, text in PREFIX_GUIDANCE.items():
        if code.startswith(prefix):
            return text
    return 'fix the finding; see `ruff rule ' + code + '`'


def pinned_ruff_version():
    for line in REQUIREMENTS.read_text(encoding='utf-8').splitlines():
        if line.startswith('ruff=='):
            return line.split('==', 1)[1].strip()
    return None


def run_ruff(ruff):
    command = [
        ruff, 'check', '--isolated', '--no-cache', '--output-format', 'json',
        '--select', SELECT, '--config', f'lint.mccabe.max-complexity={MAX_COMPLEXITY}', *PATHS,
    ]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    if completed.returncode not in (0, 1):
        raise RuntimeError(f'ruff failed (exit {completed.returncode}): {completed.stderr.strip()}')
    return json.loads(completed.stdout or '[]')


def relative(filename):
    return Path(filename).resolve().relative_to(ROOT).as_posix()


def count_findings(findings):
    counts = {}
    for finding in findings:
        per_file = counts.setdefault(relative(finding['filename']), {})
        per_file[finding['code']] = per_file.get(finding['code'], 0) + 1
    return counts


def load_baseline():
    if not BASELINE.exists():
        return {}
    return json.loads(BASELINE.read_text(encoding='utf-8'))


def regressions(counts, baseline):
    over = []
    for path, rules in sorted(counts.items()):
        for code, count in sorted(rules.items()):
            allowed = baseline.get(path, {}).get(code, 0)
            if count > allowed:
                over.append((path, code, count, allowed))
    return over


def report(over, findings):
    for path, code, count, allowed in over:
        print(f'check_lint: {path}: {code} {count} found, baseline allows {allowed}. Fix: {guidance(code)}', file=sys.stderr)
        for finding in findings:
            if relative(finding['filename']) == path and finding['code'] == code:
                row = finding['location']['row']
                print(f'  {path}:{row}: {code} {finding["message"]}', file=sys.stderr)
    print('check_lint: never raise scripts/lint_baseline.json; fix the new findings.', file=sys.stderr)


def write_baseline(counts):
    text = json.dumps(dict(sorted(counts.items())), indent=2, sort_keys=True) + '\n'
    BASELINE.write_text(text, encoding='utf-8')


def lowered_total(counts, baseline):
    before = sum(sum(rules.values()) for rules in baseline.values())
    after = sum(sum(rules.values()) for rules in counts.values())
    return before - after


def nested_imports(tree):
    """Line numbers of import statements inside a function or class body."""
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for child in ast.walk(node):
            if child is not node and isinstance(child, (ast.Import, ast.ImportFrom)):
                lines.append(child.lineno)
    return sorted(set(lines))


def package_imports(tree):
    """Sibling workbench modules a module imports with `from .x import` or `from . import x`."""
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level != 1:
            continue
        if node.module:
            names.add(node.module.split('.')[0])
        else:
            names.update(alias.name for alias in node.names)
    return names


def store_dependencies(trees):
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


def import_boundary_problems():
    trees = {path.stem: ast.parse(path.read_text(encoding='utf-8'), str(path)) for path in sorted(PACKAGE.glob('*.py'))}
    problems = []
    for name, tree in trees.items():
        for line in nested_imports(tree):
            problems.append(f'workbench/{name}.py:{line}: import inside a function or class. Fix: move it to the top of the module; {IMPORT_GUIDANCE}')
    for name in sorted(store_dependencies(trees)):
        if 'store' in package_imports(trees[name]):
            problems.append(f'workbench/{name}.py imports store, but store.py imports {name} (cycle). Fix: {IMPORT_GUIDANCE}')
    return problems


def main(argv):
    ruff = shutil.which('ruff')
    if ruff is None:
        print(f'check_lint: ruff is not installed. Install the pinned dev tool: {INSTALL_HINT}', file=sys.stderr)
        return 1
    version = subprocess.run([ruff, '--version'], capture_output=True, text=True, check=False).stdout.strip()
    pinned = pinned_ruff_version()
    if pinned and not version.endswith(pinned):
        print(f'check_lint: warning: {version} differs from the pinned ruff=={pinned}; counts may differ. {INSTALL_HINT}', file=sys.stderr)
    boundary_problems = import_boundary_problems()
    for problem in boundary_problems:
        print('check_lint:', problem, file=sys.stderr)
    if boundary_problems:
        return 1
    findings = run_ruff(ruff)
    counts = count_findings(findings)
    baseline = load_baseline()
    over = regressions(counts, baseline)
    if over:
        report(over, findings)
        return 1
    if '--update' in argv:
        write_baseline(counts)
        print(f'check_lint: baseline lowered by {lowered_total(counts, baseline)} finding(s)')
        return 0
    lower = lowered_total(counts, baseline)
    if lower > 0:
        print(f'check_lint: {lower} fewer finding(s) than the baseline; run `python3 scripts/check_lint.py --update` to lock that in')
    print(f'check_lint: {len(findings)} findings, none above scripts/lint_baseline.json')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
