"""Read-only git queries used by `check --base`."""

from __future__ import annotations

import subprocess
from pathlib import Path

RENAME_STATUS_PREFIX = "R"
RENAME_PATH_COUNT = 2
NUL = "\0"


class BaseError(Exception):
    """The base ref could not be read from git."""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)


def comparison_commit(root: Path, ref: str) -> str:
    """The commit this branch forked from, so a base branch that moved on does not cause false failures."""
    merged = _git(root, "merge-base", "--end-of-options", ref, "HEAD")
    if merged.returncode != 0:
        raise BaseError(f"no common commit with {ref}: {merged.stderr.strip()} (fetch it, with full history)")
    return merged.stdout.strip()


def file_at(root: Path, commit: str, name: str) -> str | None:
    shown = _git(root, "show", f"{commit}:./{name}")
    return shown.stdout if shown.returncode == 0 else None


def _nul_separated(output: str) -> list[str]:
    """Fields of a `-z` git listing. NUL separation keeps unusual path names exact; git never quotes them."""
    return [field for field in output.split(NUL) if field]


def renames_since(root: Path, commit: str) -> dict[str, str]:
    """New path to old path for every rename git detects between the commit and the working tree."""
    diff = _git(root, "diff", "-M", "--name-status", "--relative", "-z", commit)
    fields = _nul_separated(diff.stdout)
    renames = {}
    index = 0
    while index < len(fields):
        is_rename = fields[index].startswith(RENAME_STATUS_PREFIX)
        if is_rename and index + RENAME_PATH_COUNT < len(fields):
            renames[fields[index + RENAME_PATH_COUNT]] = fields[index + 1]
        index += 1 + (RENAME_PATH_COUNT if is_rename else 1)
    return renames


def changed_paths(root: Path, commit: str) -> list[str]:
    """Paths under root that differ from the commit: modified, added, deleted, or new and untracked."""
    tracked = _git(root, "diff", "--name-only", "--no-renames", "--relative", "-z", commit)
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted(set(_nul_separated(tracked.stdout)) | set(_nul_separated(untracked.stdout)))


def present_paths(root: Path) -> list[str]:
    """Every file under root that git tracks or would track: tracked plus untracked, minus ignored."""
    listed = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    return sorted(set(_nul_separated(listed.stdout)))


def is_work_tree(root: Path) -> bool:
    return _git(root, "rev-parse", "--is-inside-work-tree").stdout.strip() == "true"
