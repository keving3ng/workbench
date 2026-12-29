#!/usr/bin/env python3
import ast
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'workbench'
LISTED = ROOT / 'scripts' / 'status_writes.json'
TASKS = r'(?:\w+\.)?["`\[]?tasks\b["`\]]?'
INSERT = re.compile(r'(?:INSERT(?:\s+OR\s+\w+)?|REPLACE)\s+INTO\s+' + TASKS, re.IGNORECASE)
UPDATE = re.compile(
    r'UPDATE\s+(?:OR\s+\w+\s+)?(?:' + TASKS + r'|\{\})(?:\s+AS\s+\w+)?\s+SET\s+(?P<rest>(?:\'[^\']*\'|[^;\'])*)',
    re.IGNORECASE | re.DOTALL,
)
BEFORE_WHERE = re.compile(r'^(.*?)(?:\s+WHERE\s|$)', re.IGNORECASE | re.DOTALL)
STATUS_COLUMN = re.compile(r'(?:^|,)\s*(?:\w+\.)?["`\[]?status["`\]]?\s*=', re.IGNORECASE)
STATUS_IN_TUPLE = re.compile(r'\([^()=]*\bstatus\b[^()=]*\)\s*=', re.IGNORECASE)
PLACEHOLDER = '{}'
PERCENT_PLACEHOLDER = re.compile(r'%\(?\w*\)?[sdr]')
GUIDANCE = (
    'list it in scripts/status_writes.json with the route it finishes a ticket through (or "never" with the reason '
    'it cannot write done)'
)


def joined_text(node: ast.BinOp) -> str | None:
    left = sql_text(node.left)
    if left is None:
        return None
    if isinstance(node.op, ast.Mod):
        return PERCENT_PLACEHOLDER.sub(PLACEHOLDER, left)
    right = sql_text(node.right)
    return left + (PLACEHOLDER if right is None else right)


def sql_text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(
            part.value if isinstance(part, ast.Constant) else PLACEHOLDER for part in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return joined_text(node)
    return None


def assigns_status(rest: str) -> bool:
    if PLACEHOLDER in BEFORE_WHERE.match(rest)[1]:
        return True
    return STATUS_COLUMN.search(rest) is not None or STATUS_IN_TUPLE.search(rest) is not None


def writes_status(sql: str) -> bool:
    if INSERT.search(sql):
        return True
    return any(assigns_status(found['rest']) for found in UPDATE.finditer(sql))


def is_status_write(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        return isinstance(node.func, ast.Attribute) and node.func.attr == 'change_status'
    sql = sql_text(node)
    return sql is not None and writes_status(sql)


def text_pieces(node: ast.AST) -> list[ast.AST]:
    if isinstance(node, ast.JoinedStr):
        return [part for part in node.values if isinstance(part, ast.Constant)]
    if isinstance(node, ast.BinOp) and sql_text(node) is not None:
        return [side for side in (node.left, node.right) if sql_text(side) is not None]
    return []


def text_parts(node: ast.AST) -> set[int]:
    pieces = text_pieces(node)
    return {id(piece) for piece in pieces}.union(*(text_parts(piece) for piece in pieces))


def sites_in(scope: ast.AST, name: str, found: Counter, skipped: set[int]) -> None:
    for child in ast.iter_child_nodes(scope):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            sites_in(child, f'{name}.{child.name}' if name else child.name, found, skipped)
            continue
        if id(child) not in skipped and is_status_write(child):
            found[name or '<module>'] += 1
        sites_in(child, name, found, skipped | text_parts(child))


def status_writes() -> dict[str, int]:
    found: Counter = Counter()
    for path in sorted(PACKAGE.glob('*.py')):
        in_file: Counter = Counter()
        sites_in(ast.parse(path.read_text(encoding='utf-8'), str(path)), '', in_file, set())
        found.update({f'{path.name}:{name}': count for name, count in in_file.items()})
    return dict(found)


def listed_writes() -> dict[str, dict]:
    return json.loads(LISTED.read_text(encoding='utf-8'))


def problems() -> list[str]:
    found, listed = status_writes(), listed_writes()
    unlisted = [
        f'{site} writes a ticket status {count} time(s) but the list says {listed.get(site, {}).get("writes", 0)}. '
        f'Fix: {GUIDANCE}'
        for site, count in sorted(found.items())
        if listed.get(site, {}).get('writes') != count
    ]
    gone = [
        f'{site} is listed but no longer writes a ticket status. Fix: remove it from scripts/status_writes.json'
        for site in sorted(set(listed) - set(found))
    ]
    unexplained = [
        f'{site} names no finishing route and gives no reason. Fix: set "finishes" to a route, or "never" to why '
        'it cannot write done'
        for site, entry in sorted(listed.items())
        if not entry.get('finishes') and not entry.get('never')
    ]
    return unlisted + gone + unexplained


def main() -> int:
    found = problems()
    for problem in found:
        print('check_status_writes:', problem, file=sys.stderr)
    if found:
        return 1
    print(f'check_status_writes: {len(listed_writes())} status write sites listed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
