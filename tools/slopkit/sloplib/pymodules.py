"""Resolve the modules a Python file imports to files in the repo (SLOP004). A package outside the repo is None."""

from __future__ import annotations

import ast
from pathlib import Path, PurePosixPath

from sloplib.pynames import STAR

MODULE_SUFFIX = ".py"
PACKAGE_FILE = "__init__.py"


def search_roots(py_paths: tuple[str, ...]) -> list[str]:
    """Directories an absolute import may start from: the repo root, each py path and each of their parents."""
    roots = [PurePosixPath(".")]
    for path in py_paths:
        configured = PurePosixPath(path)
        roots.extend([configured, *configured.parents])
    return list(dict.fromkeys(root.as_posix() for root in roots))


def _existing_module(root: Path, base: PurePosixPath) -> str | None:
    module_file = base.with_name(base.name + MODULE_SUFFIX)
    if (root / module_file).is_file():
        return module_file.as_posix()
    if (root / base).is_dir():
        return (base / PACKAGE_FILE).as_posix()
    return None


def _relative_base(file: str, node: ast.ImportFrom) -> PurePosixPath | None:
    directory = PurePosixPath(file).parent
    for _ in range(node.level - 1):
        if directory == PurePosixPath("."):
            return None
        directory = directory.parent
    return directory.joinpath(*(node.module or "").split(".")) if node.module else directory


class ModuleResolver:
    """Finds the repo file behind an import. Disk lookups go through `root`."""

    def __init__(self, root: Path, py_paths: tuple[str, ...]) -> None:
        self.root = root
        self.roots = search_roots(py_paths)

    def _absolute(self, dotted: str) -> str | None:
        parts = dotted.split(".")
        for search_root in self.roots:
            found = _existing_module(self.root, PurePosixPath(search_root).joinpath(*parts))
            if found is not None:
                return PurePosixPath(found).as_posix()
        return None

    def _from_import(self, file: str, node: ast.ImportFrom) -> list[str]:
        """`from a import b` means module a.b when that exists, otherwise module a."""
        targets = []
        for alias in node.names:
            if node.level > 0:
                base = _relative_base(file, node)
                package = None if base is None else _existing_module(self.root, base)
                member = None if base is None or alias.name == STAR else _existing_module(self.root, base / alias.name)
            else:
                package = self._absolute(node.module or "")
                member = None if alias.name == STAR else self._absolute(f"{node.module}.{alias.name}")
            targets.append(member or package)
        return [target for target in targets if target is not None]

    def targets(self, file: str, node: ast.AST) -> list[str]:
        """Repo files that an Import or ImportFrom statement in `file` loads."""
        if isinstance(node, ast.Import):
            found = [self._absolute(alias.name) for alias in node.names]
            return [target for target in found if target is not None]
        if isinstance(node, ast.ImportFrom):
            return self._from_import(file, node)
        return []
