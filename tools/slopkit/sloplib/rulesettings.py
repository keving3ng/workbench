"""The parts of slop.config.json that set what the keg rules allow: tickets, timers, layers, restricted APIs.

Both the ESLint rules and the Python checkers read them. This module checks their shape, and under
`check --base` reports any change to them, because loosening one is a way to make a finding disappear.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

RULE_SETTING_KEYS = ("ticket_prefixes", "timers", "layers", "unassigned_files", "restricted_apis")
UNASSIGNED_CHOICES = ("off", "error")
RESTRICTED_TEXT_FIELDS = ("id", "match", "use_instead")
CHANGE_ADVICE = "rule settings change in a change of their own, which Kevin merges"


DEFAULT_TIMER_ADVICE = "the repo's scheduler or retry module"
UNASSIGNED_ERROR = "error"


@dataclass(frozen=True)
class RuleSettings:
    """The rule settings of a valid slop.config.json, as the Python checkers read them."""

    ticket_prefixes: tuple[str, ...] = ()
    timers_allow: tuple[str, ...] = ()
    timers_use_instead: str = DEFAULT_TIMER_ADVICE
    layers: tuple[dict[str, Any], ...] = ()
    unassigned_files: str = "off"
    restricted_apis: tuple[dict[str, Any], ...] = ()

    @property
    def must_assign_files(self) -> bool:
        return self.unassigned_files == UNASSIGNED_ERROR


def settings_from(raw: dict[str, Any], prefixes: tuple[str, ...]) -> RuleSettings:
    """Call after setting_problems returned nothing: the shapes are trusted here."""
    timers = raw.get("timers", {})
    return RuleSettings(
        ticket_prefixes=prefixes,
        timers_allow=tuple(timers.get("allow", [])),
        timers_use_instead=timers.get("use_instead", DEFAULT_TIMER_ADVICE),
        layers=tuple(raw.get("layers", [])),
        unassigned_files=raw.get("unassigned_files", "off"),
        restricted_apis=tuple(raw.get("restricted_apis", [])),
    )


def _is_text(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _is_text_list(value: object) -> bool:
    return isinstance(value, list) and all(_is_text(item) for item in value)


def has_ticket(value: object, prefixes: tuple[str, ...]) -> bool:
    """Whether the text holds a ticket id: a prefix, a dash and digits. With no prefixes nothing is a ticket id.

    tests/fixtures/ticket-cases.json holds the verdicts this shares with eslint/rules/ticket.js.
    """
    if not prefixes:
        return False
    pattern = r"\b(" + "|".join(re.escape(prefix) for prefix in prefixes) + r")-\d+\b"
    return isinstance(value, str) and re.search(pattern, value) is not None


def _layer_problems(layers: object) -> list[str]:
    if not isinstance(layers, list) or not all(isinstance(layer, dict) for layer in layers):
        return ["layers must be a list of objects with name, files and may_import"]
    names = [layer.get("name") for layer in layers]
    problems = []
    for layer in layers:
        name, files, may_import = layer.get("name"), layer.get("files"), layer.get("may_import", [])
        if not _is_text(name) or names.count(name) > 1:
            problems.append(f"layers: every layer needs a name of its own (found {name!r})")
        if not _is_text(files) and not (_is_text_list(files) and files):
            problems.append(f"layers: layer {name} needs files, a glob or a list of globs")
        unknown = [other for other in may_import if other not in names] if _is_text_list(may_import) else [may_import]
        if unknown:
            problems.append(f"layers: layer {name} may_import names {unknown}, which are not layers")
    return problems


def _restricted_problems(entries: object, prefixes: tuple[str, ...]) -> list[str]:
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        return ["restricted_apis must be a list of objects with id, match, only_in, use_instead and ticket"]
    problems = []
    for entry in entries:
        label = entry.get("id", "(no id)")
        if not all(_is_text(entry.get(field)) for field in RESTRICTED_TEXT_FIELDS):
            problems.append(f"restricted_apis: entry {label} needs id, match and use_instead")
        if not _is_text_list(entry.get("only_in", [])):
            problems.append(f"restricted_apis: entry {label} only_in must be a list of globs")
        if not has_ticket(entry.get("ticket"), prefixes):
            problems.append(
                f"restricted_apis: entry {label} needs a ticket id with one of ticket_prefixes "
                "(the Check ticket that asked for the restriction)"
            )
    return problems


def _timer_problems(timers: object) -> list[str]:
    if not isinstance(timers, dict) or not _is_text_list(timers.get("allow", [])):
        return ["timers must be an object with allow, a list of globs, and use_instead"]
    if "use_instead" in timers and not _is_text(timers["use_instead"]):
        return ["timers.use_instead must name the module to use instead of a bare timer"]
    return []


def setting_problems(raw: dict[str, Any], prefixes: tuple[str, ...]) -> list[str]:
    """What is wrong with the rule settings of a parsed slop.config.json; empty when they are usable."""
    problems = _timer_problems(raw.get("timers", {})) + _layer_problems(raw.get("layers", []))
    if raw.get("unassigned_files", "off") not in UNASSIGNED_CHOICES:
        problems.append(f"unassigned_files must be one of {', '.join(UNASSIGNED_CHOICES)}")
    return problems + _restricted_problems(raw.get("restricted_apis", []), prefixes)


def _settings_of(text: str) -> dict[str, Any]:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return raw if isinstance(raw, dict) else {}


def changed_settings(base_text: str, head_text: str, config_name: str) -> list[str]:
    """Rule settings that differ between two slop.config.json texts."""
    base, head = _settings_of(base_text), _settings_of(head_text)
    changed = [key for key in RULE_SETTING_KEYS if base.get(key) != head.get(key)]
    return [f"{key} in {config_name} changed ({CHANGE_ADVICE})" for key in changed]
