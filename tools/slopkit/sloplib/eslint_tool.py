from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any

from sloplib.findings import Finding, relative_path
from sloplib.repofiles import is_under, repo_files
from sloplib.toolrun import ToolError, run_for_json, run_tool

NAME = "eslint"
NPM_PACKAGES = ("eslint", "typescript-eslint", "eslint-plugin-import-x", "eslint-import-resolver-typescript")
PARSE_ERROR_RULE = "eslint/parse-error"
IGNORED_INLINE_CONFIG_RULE = "eslint/ignored-inline-config"
RUNNER_RULES = (PARSE_ERROR_RULE, IGNORED_INLINE_CONFIG_RULE)
PROBE_FILE_NAME = "__slop_probe__.ts"
SEVERITY_OFF = (0, "off")
TYPESCRIPT_SUFFIXES = frozenset({".ts", ".tsx", ".mts", ".cts"})
UNLINTED_DIRECTORY_NAMES = frozenset({"dist", "build", "coverage", "node_modules"})
LINT_FLAGS = ("--format", "json", "--no-inline-config")
END_OF_OPTIONS = "--"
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


def _is_never_linted(path: str) -> bool:
    candidate = PurePosixPath(path)
    return candidate.suffix in TYPESCRIPT_SUFFIXES and not UNLINTED_DIRECTORY_NAMES.isdisjoint(candidate.parts[:-1])


def _refuse_never_linted(root: Path, paths: tuple[str, ...]) -> None:
    hidden = [path for path in repo_files(root) if is_under(path, paths) and _is_never_linted(path)]
    if hidden:
        directories = ", ".join(sorted(UNLINTED_DIRECTORY_NAMES))
        raise ToolError(
            f"eslint never lints TypeScript under a directory named {directories}: {', '.join(hidden)}. "
            "Rename the directory, or if this is build output remove it from git and add it to .gitignore"
        )


def lint(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> list[Finding]:
    _refuse_never_linted(root, paths)
    results = _run_for_json([*LINT_FLAGS, END_OF_OPTIONS, *paths], root, versions)
    if not isinstance(results, list):
        raise ToolError("eslint printed JSON that is not a list of file results")
    return [finding for result in results for finding in _file_findings(root, result)]


def _is_enabled(setting: object) -> bool:
    severity = setting[0] if isinstance(setting, list) and setting else setting
    return severity not in SEVERITY_OFF


def enabled_rules(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> set[str]:
    enabled = set(RUNNER_RULES)
    for path in paths:
        probe = str(Path(path) / PROBE_FILE_NAME)
        printed = _run_for_json(["--print-config", probe], root, versions)
        rules = printed.get("rules", {}) if isinstance(printed, dict) else {}
        enabled.update(rule for rule, setting in rules.items() if _is_enabled(setting))
    return enabled


def autofix(root: Path, paths: tuple[str, ...], versions: dict[str, Any]) -> None:
    run_tool([binary(root, versions), "--fix", END_OF_OPTIONS, *paths], root, NAME)
