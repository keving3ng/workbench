"""Red/green proof: the same command fails on the parent commit and passes on the current tree."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

NODE_MODULES = "node_modules"


class RedGreenError(Exception):
    """The parent commit could not be checked out for the red run."""


@dataclass(frozen=True)
class RedGreen:
    red_exit: int
    green_exit: int
    red_output: str
    green_output: str

    @property
    def proven(self) -> bool:
        return self.red_exit != 0 and self.green_exit == 0


def run_captured(command: list[str], cwd: Path) -> tuple[int, str]:
    try:
        merged_output = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
        done = subprocess.run(command, cwd=cwd, text=True, check=False, **merged_output)
    except OSError as error:
        return 127, f"could not start {command[0]}: {error}\n"
    return done.returncode, done.stdout


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)


def _carry_over(root: Path, worktree: Path, keep: list[str]) -> None:
    """Copy the named files (the new test) into the parent checkout, and reuse installed node_modules."""
    for relative in keep:
        source = (root / relative).resolve()
        if root not in source.parents or not source.is_file():
            raise RedGreenError(f"--red-green-keep {relative} is not a file inside the repo")
        target = worktree / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / relative, target)
    if (root / NODE_MODULES).is_dir() and not (worktree / NODE_MODULES).exists():
        (worktree / NODE_MODULES).symlink_to(root / NODE_MODULES)


def _run_at_parent(root: Path, parent: str, command: list[str], keep: list[str]) -> tuple[int, str]:
    if parent.startswith("-"):
        raise RedGreenError(f"{parent} is not a commit")
    with tempfile.TemporaryDirectory(prefix="slop-red-") as holder:
        worktree = Path(holder) / "parent"
        added = _git(root, "worktree", "add", "--detach", str(worktree), parent)
        if added.returncode != 0:
            raise RedGreenError(f"cannot check out {parent}: {added.stderr.strip()}")
        try:
            _carry_over(root, worktree, keep)
            return run_captured(command, worktree)
        finally:
            _git(root, "worktree", "remove", "--force", str(worktree))


def run_red_green(root: Path, parent: str, command: list[str], keep: list[str]) -> RedGreen:
    red_exit, red_output = _run_at_parent(root, parent, command, keep)
    green_exit, green_output = run_captured(command, root)
    return RedGreen(red_exit, green_exit, red_output, green_output)
