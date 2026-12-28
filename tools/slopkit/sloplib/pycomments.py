from __future__ import annotations

import ast
import io
import re
import tokenize

Text = tuple[int, str]
SUPPRESSION = re.compile(
    r"#\s*((?:ruff|flake8):\s*noqa|noqa|type:\s*ignore|pyright:\s*ignore|mypy:\s*ignore-errors"
    r"|(?:ruff:\s*)?isort:\s*(?:skip_file|skip|off))\b",
    re.IGNORECASE,
)
WHITESPACE = re.compile(r"\s+")
DOCUMENTED = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
UNREADABLE = (tokenize.TokenError, SyntaxError)


def comments(source: str) -> list[Text]:
    found: list[Text] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                found.append((token.start[0], token.string))
    except UNREADABLE:
        return found
    return found


def docstrings(tree: ast.AST) -> list[Text]:
    found: list[Text] = []
    for node in ast.walk(tree):
        if not isinstance(node, DOCUMENTED) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            found.append((first.lineno, first.value.value))
    return found


def suppression_kind(comment: str) -> str | None:
    found = SUPPRESSION.search(comment)
    return None if found is None else WHITESPACE.sub(" ", found.group(1).lower())
