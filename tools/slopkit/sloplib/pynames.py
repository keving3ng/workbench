"""What the dotted names in a Python file refer to, following its imports: `t.sleep` after `import time as t`.

Only static chains of names and attributes are read. Scopes are not tracked: an import anywhere in the file
names its alias for the whole file.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

STAR = "*"


@dataclass(frozen=True)
class Use:
    node: ast.AST
    alias: str
    qualified: str


def _from_import_names(node: ast.ImportFrom) -> dict[str, str]:
    if node.level > 0 or node.module is None:
        return {}
    return {alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names if alias.name != STAR}


def _import_names(node: ast.Import) -> dict[str, str]:
    """`import a.b` binds `a`; `import a.b as c` binds `c` to a.b."""
    names = {}
    for alias in node.names:
        top_level = alias.name.split(".")[0]
        names[alias.asname or top_level] = alias.name if alias.asname else top_level
    return names


def import_aliases(tree: ast.AST) -> dict[str, str]:
    """Local name to the dotted name it was imported as."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update(_import_names(node))
        elif isinstance(node, ast.ImportFrom):
            aliases.update(_from_import_names(node))
    return aliases


def static_chain(node: ast.AST) -> list[str] | None:
    """["os", "path", "join"] for `os.path.join`; None when the expression is not only names and attributes."""
    if isinstance(node, ast.Name):
        return [node.id]
    if not isinstance(node, ast.Attribute):
        return None
    head = static_chain(node.value)
    return None if head is None else [*head, node.attr]


class _ChainCollector(ast.NodeVisitor):
    """Collects each longest name.attribute chain once, not its shorter prefixes."""

    def __init__(self) -> None:
        self.chains: list[tuple[ast.AST, list[str]]] = []

    def visit_Attribute(self, node: ast.Attribute) -> None:  # the ast visitor API fixes this name
        chain = static_chain(node)
        if chain is None:
            self.generic_visit(node)
            return
        self.chains.append((node, chain))

    def visit_Name(self, node: ast.Name) -> None:  # the ast visitor API fixes this name
        if isinstance(node.ctx, ast.Load):
            self.chains.append((node, [node.id]))


def name_chains(tree: ast.AST) -> list[tuple[ast.AST, list[str]]]:
    collector = _ChainCollector()
    collector.visit(tree)
    return collector.chains


def imported_uses(tree: ast.AST) -> list[Use]:
    """Every use of an imported name, with the dotted name it stands for."""
    aliases = import_aliases(tree)
    uses = []
    for node, chain in name_chains(tree):
        if chain[0] in aliases:
            uses.append(Use(node, chain[0], ".".join([aliases[chain[0]], *chain[1:]])))
    return uses
