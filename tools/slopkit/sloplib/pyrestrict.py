"""Find where a Python file reaches a dotted name such as `subprocess` or `time.sleep` (SLOP003, SLOP005).

An import that binds the name or something inside it is reported once, and uses through that import are not
reported again. Otherwise each use is reported, unless it provably reads another member (`time.monotonic` when
the name is `time.sleep`). A bare `time` passed around can still reach `sleep`, so it is reported.
"""

from __future__ import annotations

import ast

from sloplib.pynames import STAR, imported_uses


def _is_inside(name: str, target: str) -> bool:
    return name == target or name.startswith(f"{target}.")


def _from_import_reaches(module: str, name: str, target: str) -> bool:
    if _is_inside(module, target):
        return True
    if name == STAR:
        return target.startswith(f"{module}.")
    return _is_inside(f"{module}.{name}", target)


def _bound_name(alias: ast.alias) -> str:
    return alias.asname or alias.name.split(".")[0]


def _reaching_aliases(node: ast.AST, target: str) -> list[ast.alias]:
    if isinstance(node, ast.Import):
        return [alias for alias in node.names if _is_inside(alias.name, target)]
    if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
        return [alias for alias in node.names if _from_import_reaches(node.module, alias.name, target)]
    return []


def _use_reaches(qualified: str, target: str) -> bool:
    return _is_inside(qualified, target) or target.startswith(f"{qualified}.")


def reaching_nodes(tree: ast.AST, target: str) -> list[ast.AST]:
    """Import statements and uses in the file that reach the dotted name."""
    nodes: list[ast.AST] = []
    bound_by_import: set[str] = set()
    for node in ast.walk(tree):
        aliases = _reaching_aliases(node, target)
        if aliases:
            nodes.append(node)
            bound_by_import.update(_bound_name(alias) for alias in aliases)
    for use in imported_uses(tree):
        if use.alias not in bound_by_import and _use_reaches(use.qualified, target):
            nodes.append(use.node)
    return nodes
