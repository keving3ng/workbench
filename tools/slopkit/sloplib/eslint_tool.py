"""ESLint adapter: findings, the list of enabled rules, and autofix."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sloplib.findings import Finding, relative_path
from sloplib.toolrun import ToolError, run_for_json, run_tool

NAME = "eslint"
NPM_PACKAGES = ("eslint", "typescript-eslint", "eslint-plugin-import-x", "eslint-import-resolver-typescript")
PARSE_ERROR_RULE = "eslint/parse-error"
IGNORED_INLINE_CONFIG_RULE = "eslint/ignored-inline-config"
RUNNER_RULES = (PARSE_ERROR_RULE, IGNORED_INLINE_CONFIG_RULE)
PROBE_FILE_NAME = "__slop_probe__.ts"
SEVERITY_OFF = (0, "off")
# eslint-disable comments must not hide a finding from the ratchet: legacy findings live in the baseline instead.
LINT_FLAGS = ("--format", "json", "--no-inline-config")
# Everything after this is a path, even if a path in slop.config.json were to look like an option.
END_OF_OPTIONS = "--"
# Node's message when eslint.config.js imports a package that node_modules does not have.
MISSING_PACKAGE = re.compile(r"Cannot find (?:package|module) '([^']+)'")


def install_command(versions: dict[str, Any]) -> str:
    pinned = [f"{package}@{versions['tools'][package]}" for package in NPM_PACKAGES]
    return "npm install --save-dev --save-exact " + " ".join(pinned)


def binary(root: Path, versions: dict[str, Any]) -> str:
    path = root / "node_modules" / ".bin" / "eslint"
    if not path.is_file():
        raise ToolError(f"eslint is not installed in {root}. Run `npm ci`, or add it: {install_command(versions)}")
    return str(path)


def _run_for_json(arguments: list[str], root: Path, versions: dict[str, Any]) -> object:
    """Run eslint. A config that cannot import one of the kit's packages becomes the command that installs them."""
    try:
        return run_for_json([binary(root, versions), *arguments], root, NAME)
    except ToolError as error:
        missing = MISSING_PACKAGE.search(str(error))
        if missing is None:
            raise
        raise ToolError(f"{missing.group(1)} is not installed in {root}. Run: {install_command(versions)}") from error


def _rule_id(message: dict[str, Any]) -> str:
    if message.get("ruleId"):
        return str(message["ruleId"])
    return PARSE_ERROR_RULE if message.get("fatal") else IGNORED_INLINE_CONFIG_RULE


def _file_findings(root: Path, result: dict[str, Any]) -> list[Finding]:
    path = relative_path(root, str(result["filePath"]))
    return [
        Finding(path, int(message.get("line") or 1), _rule_id(message), str(message["message"]))
        for message in result.get("messages", [])
    ]


def lint(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> list[Finding]:
    results = _run_for_json([*LINT_FLAGS, END_OF_OPTIONS, *paths], root, versions)
    if not isinstance(results, list):
        raise ToolError("eslint printed JSON that is not a list of file results")
    return [finding for result in results for finding in _file_findings(root, result)]


def _is_enabled(setting: object) -> bool:
    severity = setting[0] if isinstance(setting, list) and setting else setting
    return severity not in SEVERITY_OFF


def enabled_rules(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> set[str]:
    """Rules switched on for a .ts file directly under each configured path, plus the runner's own ids."""
    enabled = set(RUNNER_RULES)
    for path in paths:
        probe = str(Path(path) / PROBE_FILE_NAME)
        printed = _run_for_json(["--print-config", probe], root, versions)
        rules = printed.get("rules", {}) if isinstance(printed, dict) else {}
        enabled.update(rule for rule, setting in rules.items() if _is_enabled(setting))
    return enabled


def autofix(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> None:
    run_tool([binary(root, versions), "--fix", END_OF_OPTIONS, *paths], root, NAME)
