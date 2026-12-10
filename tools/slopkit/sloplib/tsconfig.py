"""SLOP010: the repo's tsconfig must have strict mode on, with no strict-family flag switched back off.

Each option is resolved the way tsc does: the nearest config in the `extends` chain that sets it wins.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sloplib.findings import Finding

RULE = "SLOP010"
RUNNER_RULES = (RULE,)
TRAILING_COMMA = re.compile(r",(\s*[}\]])")
MAX_EXTENDS_DEPTH = 10
STRICT = "strict"
STRICT_FAMILY = (
    "strictNullChecks",
    "noImplicitAny",
    "strictFunctionTypes",
    "strictBindCallApply",
    "strictPropertyInitialization",
    "noImplicitThis",
    "alwaysStrict",
    "useUnknownInCatchVariables",
)


def _string_end(text: str, start: int) -> int:
    """Index just past the JSON string that opens at start."""
    index = start + 1
    while index < len(text) and text[index] != '"':
        index += 2 if text[index] == "\\" else 1
    return index + 1


def _comment_end(text: str, start: int) -> int:
    if text.startswith("//", start):
        newline = text.find("\n", start)
        return len(text) if newline == -1 else newline
    closing = text.find("*/", start)
    return len(text) if closing == -1 else closing + 2


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas, leaving string contents alone."""
    pieces: list[str] = []
    plain: list[str] = []
    index = 0
    while index < len(text):
        if text[index] == '"':
            end = _string_end(text, index)
            pieces.append(TRAILING_COMMA.sub(r"\1", "".join(plain)))
            pieces.append(text[index:end])
            plain = []
            index = end
        elif text.startswith(("//", "/*"), index):
            index = _comment_end(text, index)
        else:
            plain.append(text[index])
            index += 1
    pieces.append(TRAILING_COMMA.sub(r"\1", "".join(plain)))
    return "".join(pieces)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        loaded = json.loads(strip_jsonc(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _extended_path(spec: str, from_file: Path, root: Path) -> Path:
    is_relative = spec.startswith(".") or Path(spec).is_absolute()
    target = (from_file.parent / spec) if is_relative else (root / "node_modules" / spec)
    if target.is_dir():
        return target / "tsconfig.json"
    return target if target.suffix == ".json" else target.with_name(target.name + ".json")


def _extends_list(config: dict[str, Any]) -> list[str]:
    extends = config.get("extends", [])
    specs = [extends] if isinstance(extends, str) else extends
    return [spec for spec in specs if isinstance(spec, str)]


def option_setting(path: Path, root: Path, option: str, depth: int = 0) -> bool | None:
    """The effective boolean compilerOptions value, or None when no readable config sets it."""
    config = _read(path)
    if config is None or depth > MAX_EXTENDS_DEPTH:
        return None
    own = (config.get("compilerOptions") or {}).get(option)
    if isinstance(own, bool):
        return own
    for spec in reversed(_extends_list(config)):
        inherited = option_setting(_extended_path(spec, path, root), root, option, depth + 1)
        if inherited is not None:
            return inherited
    return None


def _strict_message(setting: bool | None) -> str | None:
    if setting is True:
        return None
    state = "is false" if setting is False else "is not set in this file or a readable config it extends"
    return f"compilerOptions.strict {state}"


def _family_messages(path: Path, root: Path) -> list[str]:
    switched_off = [flag for flag in STRICT_FAMILY if option_setting(path, root, flag) is False]
    return [f"compilerOptions.{flag} is false, which switches part of strict mode off" for flag in switched_off]


def strict_findings(root: Path, tsconfig_name: str) -> list[Finding]:
    path = root / tsconfig_name
    if not path.is_file():
        return [Finding(tsconfig_name, 1, RULE, f"{tsconfig_name} not found, so strict mode cannot be confirmed")]
    strict_message = _strict_message(option_setting(path, root, STRICT))
    messages = ([strict_message] if strict_message else []) + _family_messages(path, root)
    return [Finding(tsconfig_name, 1, RULE, message) for message in messages]
