#!/usr/bin/env python3
import ast
import re
import sys
from pathlib import Path

MAX_TEST_CASES = 791
MAX_TEST_LINES = 16294

TESTS = Path(__file__).resolve().parents[1] / 'tests'
NODE_TEST = re.compile(r'^\s*test\(', re.MULTILINE)


def test_methods(node: ast.ClassDef) -> list[str]:
    return [
        item.name
        for item in node.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith('test')
    ]


def python_problems(path: Path) -> tuple[list[str], int]:
    problems, count = [], 0
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'), str(path))):
        if not isinstance(node, ast.ClassDef):
            continue
        names = test_methods(node)
        count += len(names)
        problems += [
            f'{path.name}: {node.name}.{name} is defined twice; only the last one runs'
            for index, name in enumerate(names)
            if name in names[:index]
        ]
    return problems, count


def main() -> int:
    problems, cases, lines = [], 0, 0
    for path in sorted(TESTS.glob('test_*.py')):
        found, count = python_problems(path)
        problems += found
        cases += count
        lines += len(path.read_text(encoding='utf-8').splitlines())
    for path in sorted(TESTS.glob('*.test.js')):
        text = path.read_text(encoding='utf-8')
        cases += len(NODE_TEST.findall(text))
        lines += len(text.splitlines())
    if cases > MAX_TEST_CASES:
        problems.append(f'{cases} test cases exceed the ceiling of {MAX_TEST_CASES}')
    if lines > MAX_TEST_LINES:
        problems.append(f'{lines} test lines exceed the ceiling of {MAX_TEST_LINES}')
    for problem in problems:
        print('check_tests:', problem, file=sys.stderr)
    if problems:
        print(
            'check_tests: see "Testing" in AGENTS.md; the ceilings are a fixed baseline plus 10%, '
            'so trim or table tests instead of raising them.',
            file=sys.stderr,
        )
        return 1
    print(f'check_tests: {cases} test cases, {lines} test lines (ceilings {MAX_TEST_CASES} / {MAX_TEST_LINES})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
