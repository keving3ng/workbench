"""Ruff adapter: findings, the list of enabled rules, and autofix. Ruff is a dev-only binary at the pinned version."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from sloplib.findings import Finding, relative_path
from sloplib.toolrun import ToolError, run_for_json, run_tool

NAME = "ruff"
SYNTAX_ERROR_RULE = "ruff/invalid-syntax"
RUNNER_RULES = (SYNTAX_ERROR_RULE,)
RUFF_SYNTAX_CODES = (None, "", "invalid-syntax")
ENABLED_BLOCK = re.compile(r"^linter\.rules\.enabled = \[\n(.*?)^\]", re.MULTILINE | re.DOTALL)
# A noqa comment must not hide a finding from the ratchet: legacy findings live in the baseline instead.
LINT_FLAGS = ("check", "--output-format", "json", "--ignore-noqa")
# Everything after this is a path, even if a path in slop.config.json were to look like an option.
END_OF_OPTIONS = "--"
RULE_CODE = re.compile(r"\(([A-Z]+[0-9]+)\),?\s*$", re.MULTILINE)


def _path_ruff_version() -> str | None:
    if shutil.which("ruff") is None:
        return None
    printed = run_tool(["ruff", "--version"], Path.cwd(), NAME).stdout.split()
    return printed[-1] if printed else None


def command(versions: dict[str, Any]) -> list[str]:
    """The pinned ruff: the one on PATH when its version matches, otherwise through uvx."""
    pinned = str(versions["tools"]["ruff"])
    found = _path_ruff_version()
    if found == pinned:
        return ["ruff"]
    if shutil.which("uvx") is not None:
        return ["uvx", f"ruff@{pinned}"]
    have = f"ruff {found} is on PATH but" if found else "ruff is not installed and"
    raise ToolError(
        f"{have} the kit pins ruff {pinned}. Install uv (`brew install uv`, or see docs.astral.sh/uv) "
        f"so it runs as `uvx ruff@{pinned}`, or run `pip install ruff=={pinned}`."
    )


def _finding(root: Path, item: dict[str, Any]) -> Finding:
    code = item.get("code")
    rule = SYNTAX_ERROR_RULE if code in RUFF_SYNTAX_CODES else str(code)
    row = int((item.get("location") or {}).get("row") or 1)
    return Finding(relative_path(root, str(item["filename"])), row, rule, str(item["message"]))


def lint(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> list[Finding]:
    results = run_for_json([*command(versions), *LINT_FLAGS, END_OF_OPTIONS, *paths], root, NAME)
    if not isinstance(results, list):
        raise ToolError("ruff printed JSON that is not a list of findings")
    return [_finding(root, item) for item in results]


def enabled_rules(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> set[str]:
    """Rule codes ruff reports as enabled for the configured paths, plus the runner's own ids."""
    shown = run_tool([*command(versions), "check", "--show-settings", END_OF_OPTIONS, *paths], root, NAME)
    block = ENABLED_BLOCK.search(shown.stdout)
    if shown.returncode != 0 or block is None:
        raise ToolError(f"ruff --show-settings did not list enabled rules:\n{shown.stderr.strip()}")
    return set(RULE_CODE.findall(block.group(1))) | set(RUNNER_RULES)


def autofix(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> None:
    run_tool([*command(versions), "check", "--fix", END_OF_OPTIONS, *paths], root, NAME)
