"""`check --base`: nothing that configures the linters may change, and there is one config per tool, at the root.

A lint config can switch a rule off or exclude files for part of the repo (an override block, per-file-ignores,
extend-exclude), and the vendored kit decides what is checked at all. Their content is code or free-form config,
so it cannot be compared for "looser": any change counts, and is merged on its own after a human looked at it.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

import tomllib

from sloplib.findings import VENDORED_KIT_PREFIX
from sloplib.gitread import changed_paths, file_at, present_paths

LINT_CONFIG_NAME = re.compile(r"(eslint\.config\.(js|mjs|cjs|ts|mts|cts)|\.eslintignore|\.?ruff\.toml)", re.IGNORECASE)
# Ignore files decide which files ruff and eslint see (ruff's walker honours .gitignore and .ignore; .rgignore is
# the same family), so a change to one (root or nested) is a lint-scope change. They are only lint config for
# change detection: a nested ignore file is normal and never "a nested lint config".
LINT_SCOPE_NAMES = frozenset({".gitignore", ".ignore", ".rgignore"})
PYPROJECT_NAME = "pyproject.toml"
UNREADABLE = "unreadable"
ROOT = PurePosixPath(".")


def _ruff_table(text: str | None) -> object:
    """The [tool.ruff] part of a pyproject.toml text; the rest of that file is free to change."""
    if text is None:
        return None
    try:
        return tomllib.loads(text).get("tool", {}).get("ruff")
    except tomllib.TOMLDecodeError:
        return UNREADABLE


def _read_text(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _is_pyproject(path: str) -> bool:
    return PurePosixPath(path).name.lower() == PYPROJECT_NAME


def _is_lint_config_name(path: str) -> bool:
    return LINT_CONFIG_NAME.fullmatch(PurePosixPath(path).name) is not None


def _is_lint_scope_file(path: str) -> bool:
    return PurePosixPath(path).name.lower() in LINT_SCOPE_NAMES


def _pyproject_changed(root: Path, commit: str, path: str) -> bool:
    before = _ruff_table(file_at(root, commit, path))
    after = _ruff_table(_read_text(root / path))
    return before != after or UNREADABLE in (before, after)


def _configures_lint(root: Path, path: str) -> bool:
    if _is_pyproject(path):
        return _ruff_table(_read_text(root / path)) is not None
    return _is_lint_config_name(path)


def _is_nested(path: str) -> bool:
    return PurePosixPath(path).parent != ROOT


def _change_problem(root: Path, commit: str, path: str) -> str | None:
    if path.startswith(VENDORED_KIT_PREFIX):
        return (
            f"vendored kit file {path} changed (a kit upgrade is its own change: only tools/slopkit, made by "
            "sync.py, merged by Kevin after `sync.py drift` passes from kegclaude)"
        )
    if _is_pyproject(path):
        is_changed_config = _pyproject_changed(root, commit, path)
    else:
        is_changed_config = _is_lint_config_name(path) or _is_lint_scope_file(path)
    if is_changed_config:
        return f"lint config {path} changed (a lint config change is merged on its own by Kevin, not inside other work)"
    return None


def _nested_problems(root: Path) -> list[str]:
    nested = [
        path for path in present_paths(root)
        if _is_nested(path) and not path.startswith(VENDORED_KIT_PREFIX) and _configures_lint(root, path)
    ]
    return [f"nested lint config {path} is not allowed: each tool has one config, at the repo root" for path in nested]


def lint_config_problems(root: Path, commit: str) -> list[str]:
    changes = [_change_problem(root, commit, path) for path in changed_paths(root, commit)]
    return [problem for problem in changes if problem is not None] + _nested_problems(root)
