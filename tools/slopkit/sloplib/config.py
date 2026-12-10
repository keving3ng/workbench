"""Read and validate the repo-owned slop.config.json."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sloplib import rulesettings
from sloplib.guidance import suggests_suppression

CONFIG_NAME = "slop.config.json"
DEFAULT_TSCONFIG = "tsconfig.json"
BASELINE_KEY = "baseline"
BASELINE_RETIRED = "retired"
PLACEHOLDER_PREFIX = "REPLACE"
OPTION_PREFIX = "-"
TEST_NAME = re.compile(r"[A-Za-z0-9_-]+")
BAD_TEST_ENTRY = "proof.tests entries need a command and a name made of letters, digits, - or _"


class ConfigError(Exception):
    """slop.config.json is missing or wrong; the message says what to change."""


@dataclass(frozen=True)
class RepoConfig:
    root: Path
    ticket_prefixes: tuple[str, ...]
    ts_paths: tuple[str, ...] | None
    py_paths: tuple[str, ...] | None
    tsconfig: str
    guidance: dict[str, str]
    baseline_retired: bool
    test_commands: tuple[tuple[str, str], ...] = ()
    rules: rulesettings.RuleSettings = field(default_factory=rulesettings.RuleSettings)


def _string_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{CONFIG_NAME}: {where} must be a non-empty list of strings")
    return tuple(value)


def _language_paths(raw: dict[str, Any], language: str, root: Path) -> tuple[str, ...] | None:
    section = raw.get(language)
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ConfigError(f"{CONFIG_NAME}: {language} must be an object with a paths list")
    paths = _string_list(section.get("paths"), f"{language}.paths")
    for path in paths:
        _require_repo_path(root, path, f"{language}.paths")
    return paths


def _require_repo_path(root: Path, path: str, where: str) -> None:
    """A configured path is handed to eslint and ruff, so it must be a real location inside the repo."""
    if path.startswith(OPTION_PREFIX):
        raise ConfigError(f"{CONFIG_NAME}: {where} entry {path} must not start with '-' (it would read as an option)")
    resolved = (root / path).resolve()
    if resolved != root and root not in resolved.parents:
        raise ConfigError(f"{CONFIG_NAME}: {where} entry {path} resolves to {resolved}, which is outside the repo")
    if not resolved.exists():
        raise ConfigError(f"{CONFIG_NAME}: {where} names {path}, which does not exist")


def _ticket_prefixes(raw: dict[str, Any]) -> tuple[str, ...]:
    prefixes = _string_list(raw.get("ticket_prefixes"), "ticket_prefixes")
    if PLACEHOLDER_PREFIX in prefixes:
        raise ConfigError(f"{CONFIG_NAME}: replace the {PLACEHOLDER_PREFIX} placeholder in ticket_prefixes")
    return prefixes


def _guidance(raw: dict[str, Any]) -> dict[str, str]:
    guidance = raw.get("guidance", {})
    if not isinstance(guidance, dict):
        raise ConfigError(f"{CONFIG_NAME}: guidance must be an object of rule id to text")
    table = {str(rule): str(text) for rule, text in guidance.items()}
    for rule, text in table.items():
        if suggests_suppression(text):
            raise ConfigError(
                f"{CONFIG_NAME}: guidance for {rule} tells the reader to hide the finding. "
                "Guidance names the root-cause fix: what to write instead."
            )
    return table


def _test_commands(raw: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    """The repo's test commands for `slop.py proof`: proof.tests is a list of {name, command}."""
    tests = (raw.get("proof") or {}).get("tests", [])
    if not isinstance(tests, list) or not all(isinstance(test, dict) for test in tests):
        raise ConfigError(f"{CONFIG_NAME}: proof.tests must be a list of objects with name and command")
    commands = []
    for test in tests:
        name, command = test.get("name"), test.get("command")
        if not isinstance(name, str) or not isinstance(command, str) or not TEST_NAME.fullmatch(name):
            raise ConfigError(f"{CONFIG_NAME}: {BAD_TEST_ENTRY}")
        commands.append((name, command))
    return tuple(commands)


def parse_config(text: str, root: Path) -> RepoConfig:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise ConfigError(f"{CONFIG_NAME} is not valid JSON: {error}") from error
    if not isinstance(raw, dict):
        raise ConfigError(f"{CONFIG_NAME} must be a JSON object")
    ts_paths = _language_paths(raw, "ts", root)
    py_paths = _language_paths(raw, "py", root)
    if ts_paths is None and py_paths is None:
        raise ConfigError(f"{CONFIG_NAME}: add a ts or py section, otherwise there is nothing to lint")
    prefixes = _ticket_prefixes(raw)
    for problem in rulesettings.setting_problems(raw, prefixes):
        raise ConfigError(f"{CONFIG_NAME}: {problem}")
    ts_section = raw.get("ts") or {}
    tsconfig = str(ts_section.get("tsconfig", DEFAULT_TSCONFIG))
    if ts_paths is not None and (root / tsconfig).exists():
        _require_repo_path(root, tsconfig, "ts.tsconfig")
    return RepoConfig(
        root=root,
        ticket_prefixes=prefixes,
        ts_paths=ts_paths,
        py_paths=py_paths,
        tsconfig=tsconfig,
        guidance=_guidance(raw),
        baseline_retired=raw.get(BASELINE_KEY) == BASELINE_RETIRED,
        test_commands=_test_commands(raw),
        rules=rulesettings.settings_from(raw, prefixes),
    )


def load_config(root: Path) -> RepoConfig:
    path = root / CONFIG_NAME
    if not path.is_file():
        raise ConfigError(f"{path} not found. Run slop.py from the repo root of a repo that has adopted the kit.")
    return parse_config(path.read_text(encoding="utf-8"), root)


LANGUAGES = ("ts", "py")


@dataclass(frozen=True)
class LintScope:
    """What a slop.config.json puts under lint: the paths per language and the tsconfig that is checked."""

    paths: dict[str, tuple[str, ...]]
    tsconfig: str | None


def scope_of(config: RepoConfig) -> LintScope:
    paths = {"ts": config.ts_paths, "py": config.py_paths}
    present = {language: found for language, found in paths.items() if found is not None}
    return LintScope(present, config.tsconfig if config.ts_paths is not None else None)


def scope_of_text(text: str) -> LintScope | None:
    """The scope of a slop.config.json from another commit; None when that text is unreadable."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None
    sections = {language: raw[language] for language in LANGUAGES if isinstance(raw.get(language), dict)}
    paths = {}
    for language, section in sections.items():
        paths[language] = tuple(str(path) for path in section.get("paths") or ())
    tsconfig = str(sections["ts"].get("tsconfig", DEFAULT_TSCONFIG)) if "ts" in sections else None
    return LintScope(paths, tsconfig)


def is_retired_text(text: str) -> bool:
    """Whether a slop.config.json text (for example from another commit) has the retired marker."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        return False
    return isinstance(raw, dict) and raw.get(BASELINE_KEY) == BASELINE_RETIRED


def mark_baseline_retired(root: Path) -> None:
    """Record in slop.config.json that the baseline reached zero, so no later baseline is accepted."""
    path = root / CONFIG_NAME
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw[BASELINE_KEY] = BASELINE_RETIRED
    path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
