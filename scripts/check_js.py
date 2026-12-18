#!/usr/bin/env python3
"""Static checks for the browser JS in workbench/static; runs in `npm test`.

Stdlib only (the repo has no npm dependencies). Each rule prints file:line and fix guidance:

1. raw-fetch: `fetch(` only inside api() in app.js.
2. window-global: no `window.<name> =` (or globalThis/self, dot or bracket) assignments.
3. empty-catch: no `.catch(() => {})` or `catch {}`.
4. timer: setTimeout/setInterval only inside the named helpers in TIMER_OWNERS.
5. layout: per-file counts of lines over 160 characters and lines holding more than one
   statement may only go down (scripts/js_baseline.json).
6. test-slices-app: tests/*.js never read workbench/static/app.js; they require() the module that
   holds the code under test (BENCH-105).

Existing instances of rules 1-4 are listed in scripts/js_baseline.json under "exceptions" with the
ticket that removes them; an exception is keyed by file, rule and the enclosing top-level owner
(function, const, or `$('#id') event` handler), so a new instance anywhere else still fails.
Run `python3 scripts/check_js.py --update` after removing instances to lower the baseline; it
refuses to raise any count.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'workbench' / 'static'
TESTS = ROOT / 'tests'
BASELINE = ROOT / 'scripts' / 'js_baseline.json'
MAX_LINE_LENGTH = 160

GUIDANCE = {
    'raw-fetch': "call api(); it adds the same-origin header and session handling",
    'window-global': 'keep state in a module-scoped variable',
    'empty-catch': 'show the error with toast() or rethrow; a failed refresh must be visible',
    'timer': 'no timers as patches (DOC-785A5CB825D0 L7); fix the event/render ordering instead',
    'long_lines': f'keep lines at or under {MAX_LINE_LENGTH} characters; split the statement',
    'multi_statement_lines': 'put one statement per line; conventions.md: explicit over clever',
    'test-slices-app': (
        'tests must require modules, not slice app.js; move the code under test into its own '
        'workbench/static module (see labels.js, audit.js) and require() it'
    ),
}

FETCH_OWNERS = {'app.js': {'api'}, 'asks.js': {'api'}, 'okr.js': {'api'}}
TIMER_OWNERS = {
    'app.js': {
        'toast': 'toast expiry',
        '#search input': 'search debounce',
        '#omnibox-input input': 'omnibox debounce',
        'showWorkspace': 'refresh scheduler: polls the change marker, redraws only when it moved',
    },
    'omnibox.js': {
        'scheduleRemoteSearch': 'omnibox debounce',
    },
}

REGEX_PRECEDERS = set('(,=:[!&|?{};+-*%<>~^')
REGEX_KEYWORDS = ('return', 'typeof', 'case', 'in', 'of', 'delete', 'void', 'throw', 'new')

FETCH = re.compile(r'(?<![\w.$])fetch\s*\(')
WINDOW_ASSIGN = re.compile(r'(?<![\w.$])(?:window|globalThis|self)(?:\.[A-Za-z_$][\w$]*|\[[^\]]+\])\s*=(?!=)')
EMPTY_CATCH = re.compile(
    r'\.catch\(\s*(?:\(\s*[\w$]*\s*\)|[\w$]+)\s*=>\s*\{\s*\}\s*\)'
    r'|\bcatch\s*(?:\(\s*[\w$]*\s*\))?\s*\{\s*\}'
)
APP_SOURCE = re.compile(r'static/app\.js')
TIMER = re.compile(r'(?<![\w.$])(?:window\.)?(setTimeout|setInterval)\s*\(')
FOR_HEADER = re.compile(r'\bfor\s*\([^()]*(?:\([^()]*\)[^()]*)*\)')
SECOND_STATEMENT = re.compile(r';\s*[^\s;})\]]')
MODULE_WRAPPER = re.compile(r'^\(function\s*\(\s*root\s*\)\s*\{')
MODULE_INDENT = '  '
OWNER_PATTERNS = (
    re.compile(r'^(?:async\s+)?function\s*\*?\s*([\w$]+)'),
    re.compile(r'^(?:const|let|var)\s+([\w$]+)\s*='),
    re.compile(r"""^\$\(['"]#([\w-]+)['"]\)\??\.(?:addEventListener\(['"](\w+)['"]|on(\w+)\s*=)"""),
)


class Scanner:
    """Blanks string, template, regex and comment contents so the rules only see code."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.out = []
        self.index = 0
        self.template_depths = []
        self.brace_depth = 0

    def previous_code_char(self) -> str:
        for char in reversed(self.out):
            if not char.isspace():
                return char
        return ''

    def previous_word(self) -> str:
        match = re.search(r'([A-Za-z_$][\w$]*)\s*$', ''.join(self.out[-20:]))
        return match.group(1) if match else ''

    def regex_allowed(self) -> bool:
        previous = self.previous_code_char()
        return previous == '' or previous in REGEX_PRECEDERS or self.previous_word() in REGEX_KEYWORDS

    def blank(self, char: str) -> None:
        self.out.append('\n' if char == '\n' else '_')

    def skip_line_comment(self) -> None:
        while self.index < len(self.text) and self.text[self.index] != '\n':
            self.out.append(' ')
            self.index += 1

    def skip_block_comment(self) -> None:
        end = self.text.find('*/', self.index + 2)
        end = len(self.text) if end == -1 else end + 2
        for char in self.text[self.index:end]:
            self.out.append('\n' if char == '\n' else ' ')
        self.index = end

    def skip_quoted(self, quote: str) -> None:
        self.out.append(quote)
        self.index += 1
        while self.index < len(self.text):
            char = self.text[self.index]
            if char == '\\':
                self.blank(char)
                self.blank(self.text[self.index + 1] if self.index + 1 < len(self.text) else '_')
                self.index += 2
                continue
            if char == quote or char == '\n':
                self.out.append(char)
                self.index += 1
                return
            self.blank(char)
            self.index += 1

    def skip_regex(self) -> None:
        self.out.append('/')
        self.index += 1
        in_class = False
        while self.index < len(self.text):
            char = self.text[self.index]
            if char == '\\':
                self.blank(char)
                self.blank('_')
                self.index += 2
                continue
            if char == '\n':
                return
            if char == '[':
                in_class = True
            elif char == ']':
                in_class = False
            elif char == '/' and not in_class:
                self.out.append('/')
                self.index += 1
                return
            self.blank(char)
            self.index += 1

    def skip_template(self) -> None:
        """Blank template text up to its end or the next ${, which resumes code."""
        while self.index < len(self.text):
            char = self.text[self.index]
            if char == '\\':
                self.blank(char)
                self.blank('_')
                self.index += 2
                continue
            if char == '`':
                self.out.append('`')
                self.index += 1
                return
            if self.text.startswith('${', self.index):
                self.out.append('${')
                self.index += 2
                self.template_depths.append(self.brace_depth)
                self.brace_depth += 1
                return
            self.blank(char)
            self.index += 1

    def scan_code_char(self, char: str) -> None:
        following = self.text[self.index + 1] if self.index + 1 < len(self.text) else ''
        if char == '/' and following == '/':
            self.skip_line_comment()
        elif char == '/' and following == '*':
            self.skip_block_comment()
        elif char in '\'"':
            self.skip_quoted(char)
        elif char == '`':
            self.out.append('`')
            self.index += 1
            self.skip_template()
        elif char == '/' and self.regex_allowed():
            self.skip_regex()
        else:
            self.scan_brace(char)

    def scan_brace(self, char: str) -> None:
        if char == '{':
            self.brace_depth += 1
        elif char == '}':
            self.brace_depth -= 1
            if self.template_depths and self.template_depths[-1] == self.brace_depth:
                self.template_depths.pop()
                self.out.append('}')
                self.index += 1
                self.skip_template()
                return
        self.out.append(char)
        self.index += 1

    def code(self) -> str:
        while self.index < len(self.text):
            self.scan_code_char(self.text[self.index])
        return ''.join(self.out)


def owner_of(line: str) -> str | None:
    for pattern in OWNER_PATTERNS:
        match = pattern.match(line)
        if not match:
            continue
        groups = [group for group in match.groups() if group]
        if pattern is OWNER_PATTERNS[2]:
            return f'#{groups[0]} {groups[1]}'
        return groups[0]
    return None


def is_module_wrapper(raw_lines: list[str]) -> bool:
    """True for files whose code sits inside one `(function (root) { ... })` wrapper."""
    code = [line for line in raw_lines if line.strip() and line.strip() not in ("'use strict';", '"use strict";')]
    return bool(code) and bool(MODULE_WRAPPER.match(code[0]))


def declaration_text(line: str, wrapped: bool) -> str:
    """The text to match owner patterns against: column 0, or the wrapper body's own indent."""
    if not wrapped:
        return line
    if line.startswith(MODULE_INDENT) and not line.startswith(MODULE_INDENT + ' '):
        return line[len(MODULE_INDENT):]
    return ''


def owners_by_line(raw_lines: list[str]) -> list[str | None]:
    wrapped = is_module_wrapper(raw_lines)
    owners, current = [], '<top level>'
    for line in raw_lines:
        found = owner_of(declaration_text(line, wrapped))
        if found:
            current = found
        owners.append(current)
    return owners


def is_multi_statement(code_line: str) -> bool:
    without_for = FOR_HEADER.sub('for()', code_line)
    return bool(SECOND_STATEMENT.search(without_for))


def rule_findings(name: str, raw_lines: list[str], code_lines: list[str]) -> list[tuple]:
    owners = owners_by_line(raw_lines)
    findings = []
    for number, code_line in enumerate(code_lines, 1):
        owner = owners[number - 1]
        if FETCH.search(code_line) and owner not in FETCH_OWNERS.get(name, set()):
            findings.append(('raw-fetch', number, owner))
        if WINDOW_ASSIGN.search(code_line):
            findings.append(('window-global', number, owner))
        for _ in EMPTY_CATCH.finditer(code_line):
            findings.append(('empty-catch', number, owner))
        for _ in TIMER.finditer(code_line):
            if owner not in TIMER_OWNERS.get(name, {}):
                findings.append(('timer', number, owner))
    return findings


def layout_counts(raw_lines: list[str], code_lines: list[str]) -> dict[str, int]:
    return {
        'long_lines': sum(1 for line in raw_lines if len(line) > MAX_LINE_LENGTH),
        'multi_statement_lines': sum(1 for line in code_lines if is_multi_statement(line)),
    }


def analyse(path: Path) -> tuple[list[tuple], dict[str, int]]:
    text = path.read_text(encoding='utf-8')
    raw_lines = text.splitlines()
    code_lines = Scanner(text).code().splitlines()
    return rule_findings(path.name, raw_lines, code_lines), layout_counts(raw_lines, code_lines)


def load_baseline() -> dict:
    if not BASELINE.exists():
        return {'exceptions': [], 'layout': {}}
    return json.loads(BASELINE.read_text(encoding='utf-8'))


def exception_allowance(baseline: dict) -> dict:
    allowed = {}
    for entry in baseline['exceptions']:
        allowed[(entry['file'], entry['rule'], entry['owner'])] = entry['count']
    return allowed


def rule_problems(results: dict, baseline: dict) -> tuple[list[str], dict]:
    allowed = exception_allowance(baseline)
    grouped = {}
    for file, (findings, _) in results.items():
        for rule, number, owner in findings:
            grouped.setdefault((file, rule, owner), []).append(number)
    problems = []
    for key, numbers in sorted(grouped.items()):
        if len(numbers) > allowed.get(key, 0):
            file, rule, owner = key
            lines = ', '.join(f'{file}:{number}' for number in numbers)
            problems.append(
                f'{rule} in {owner} ({lines}): {len(numbers)} found, baseline '
                f'allows {allowed.get(key, 0)}. Fix: {GUIDANCE[rule]}'
            )
    return problems, grouped


def layout_problems(results: dict, baseline: dict) -> list[str]:
    problems = []
    for file, (_, counts) in sorted(results.items()):
        for rule, count in sorted(counts.items()):
            allowed = baseline['layout'].get(file, {}).get(rule, 0)
            if count > allowed:
                problems.append(f'{file}: {rule} {count} found, baseline allows {allowed}. Fix: {GUIDANCE[rule]}')
    return problems


def lowered_baseline(results: dict, grouped: dict, baseline: dict) -> dict:
    exceptions = []
    for entry in baseline['exceptions']:
        count = len(grouped.get((entry['file'], entry['rule'], entry['owner']), []))
        if count:
            exceptions.append({**entry, 'count': count})
    layout = {file: counts for file, (_, counts) in sorted(results.items()) if any(counts.values())}
    return {'exceptions': exceptions, 'layout': layout}


def test_problems() -> list[str]:
    problems = []
    for path in sorted(TESTS.glob('*.js')):
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if APP_SOURCE.search(line):
                location = f'{path.relative_to(ROOT).as_posix()}:{number}'
                problems.append(f'test-slices-app ({location}): Fix: {GUIDANCE["test-slices-app"]}')
    return problems


def main(argv: list[str]) -> int:
    results = {path.relative_to(ROOT).as_posix(): analyse(path) for path in sorted(STATIC.glob('*.js'))}
    baseline = load_baseline()
    problems, grouped = rule_problems(results, baseline)
    problems += layout_problems(results, baseline)
    problems += test_problems()
    for problem in problems:
        print('check_js:', problem, file=sys.stderr)
    if problems:
        print('check_js: never raise scripts/js_baseline.json; fix the new instances.', file=sys.stderr)
        return 1
    if '--update' in argv:
        BASELINE.write_text(json.dumps(lowered_baseline(results, grouped, baseline), indent=2) + '\n', encoding='utf-8')
        print('check_js: baseline lowered to the current counts')
        return 0
    print(f'check_js: {len(results)} files, nothing above scripts/js_baseline.json')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
