"""Which files the kit's own checkers read: what git tracks or would track, like ruff, which skips ignored files."""

from __future__ import annotations

import os
from pathlib import Path

from sloplib.findings import VENDORED_KIT_PREFIX
from sloplib.gitread import is_work_tree, present_paths

GIT_DIRECTORY = ".git"
HERE = "."


def _walked_paths(root: Path) -> list[str]:
    """Every file under root, for a directory that is not a git checkout."""
    files = [path for path in root.rglob("*") if path.is_file() and GIT_DIRECTORY not in path.parts]
    return sorted(path.relative_to(root).as_posix() for path in files)


def repo_files(root: Path) -> list[str]:
    """Repo-relative paths of the files to check. The vendored kit is guarded by self-check, not linted."""
    listed = present_paths(root) if is_work_tree(root) else _walked_paths(root)
    return [path for path in listed if not path.startswith(VENDORED_KIT_PREFIX) and (root / path).is_file()]


def is_under(path: str, directories: tuple[str, ...]) -> bool:
    for directory in directories:
        normal = os.path.normpath(directory).replace(os.sep, "/")
        if normal == HERE or path == normal or path.startswith(f"{normal}/"):
            return True
    return False
