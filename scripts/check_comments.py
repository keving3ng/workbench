#!/usr/bin/env python3
import argparse
import ast
import io
import subprocess
import sys
import tokenize
from collections.abc import Callable
from pathlib import Path

from check_js import Scanner

DESCRIPTION = 'No-comment rule (AGENTCONFIG-47): code, tests, scripts, YAML and Dockerfiles carry no comments.'
ROOT = Path(__file__).resolve().parents[1]
EXEMPT_PREFIXES = ('tools/slopkit/',)
GUIDANCE = (
    'Delete the comment. If it explains a choice, check the code is correct and fix it if not. '
    'If the code needs explaining, rewrite it so it does not. A reason or a shortcut goes on the ticket.'
)
DOCUMENTED = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
HASH_QUOTES = '\'"'


def is_shebang(number: int, text: str) -> bool:
    return number == 1 and text.startswith('#!')


def python_comments(text: str) -> list[int]:
    found = [
        token.start[0]
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.COMMENT and not is_shebang(token.start[0], token.string)
    ]
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, DOCUMENTED) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            found.append(first.lineno)
    return found


def script_comments(text: str) -> list[int]:
    scanner = Scanner(text)
    scanner.code()
    return scanner.comment_lines


def css_comments(text: str) -> list[int]:
    found, index, quote = [], 0, ''
    while index < len(text):
        char = text[index]
        if quote:
            if char == '\\':
                index += 1
            elif char == quote:
                quote = ''
        elif char in HASH_QUOTES:
            quote = char
        elif text.startswith('/*', index):
            found.append(text.count('\n', 0, index) + 1)
            end = text.find('*/', index + 2)
            index = len(text) if end == -1 else end + 1
        index += 1
    return found


def html_comments(text: str) -> list[int]:
    found, index = [], text.find('<!--')
    while index != -1:
        found.append(text.count('\n', 0, index) + 1)
        index = text.find('<!--', index + 4)
    return found


def hash_comment_column(line: str) -> int:
    quote = ''
    for column, char in enumerate(line):
        if quote:
            quote = '' if char == quote else quote
        elif char in HASH_QUOTES:
            quote = char
        elif char == '#' and (column == 0 or line[column - 1].isspace()):
            return column
    return -1


def hash_comments(text: str) -> list[int]:
    return [
        number
        for number, line in enumerate(text.splitlines(), 1)
        if hash_comment_column(line) != -1 and not is_shebang(number, line)
    ]


FINDERS: dict[str, Callable[[str], list[int]]] = {
    '.py': python_comments,
    '.js': script_comments,
    '.mjs': script_comments,
    '.cjs': script_comments,
    '.css': css_comments,
    '.html': html_comments,
    '.sh': hash_comments,
    '.yml': hash_comments,
    '.yaml': hash_comments,
    '.toml': hash_comments,
}


def finder_for(path: Path) -> Callable[[str], list[int]] | None:
    if path.name == 'Dockerfile' or path.name.startswith('Dockerfile.'):
        return hash_comments
    return FINDERS.get(path.suffix)


def tracked_files() -> list[Path]:
    listed = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / name for name in listed.splitlines() if not name.startswith(EXEMPT_PREFIXES)]


def problems_in(path: Path) -> list[str]:
    finder = finder_for(path)
    if finder is None or not path.is_file():
        return []
    label = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
    return [f'{label}:{number}' for number in sorted(finder(path.read_text(encoding='utf-8')))]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument('paths', nargs='*', type=Path, help='files to check; default: every tracked file')
    paths = [path.resolve() for path in parser.parse_args(argv).paths] or tracked_files()
    problems = [problem for path in paths for problem in problems_in(path)]
    for problem in problems:
        print(f'check_comments: {problem}: comment or docstring.', file=sys.stderr)
    if problems:
        print(f'check_comments: {len(problems)} found. Fix: {GUIDANCE}', file=sys.stderr)
        return 1
    print(f'check_comments: {len(paths)} files, no comments')
    return 0

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
