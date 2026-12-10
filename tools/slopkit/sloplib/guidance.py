"""Rule id to "what to do instead". The kit table, with repo entries from slop.config.json on top.

A key is a rule id, or a family: a prefix ending in `*` ("UP*") that covers every rule id starting with it.
An exact entry wins over a family, and the longest family wins over a shorter one.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

GUIDANCE_NAME = "guidance.json"
FAMILY_MARK = "*"
MISSING_GUIDANCE = (
    "Fix the root cause in the code; do not suppress the rule or raise the baseline. "
    "(The kit has no specific guidance for {rule} yet.)"
)
# Guidance must name the root-cause fix. These are the ways a text can point at hiding the finding instead.
# A negated sentence ("do not add a noqa") matches too: say what to do, not what to avoid.
SUPPRESSION_ADVICE = (
    re.compile(
        r"\b(add|use|insert|put|write|append|leave|keep)\b[^.;]*"
        r"(noqa|eslint-disable|type:\s*ignore|pyright:\s*ignore|ts-ignore|ts-expect-error|ts-nocheck)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(disable|turn off|switch off|silence|suppress|ignore|exclude|skip)\s+"
        r"(?:(?:the|this|that|these|those|a|an|its|eslint|ruff|lint)\s+){0,3}"
        r"(rule|check|finding|warning|lint|linter|error)s?\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(raise|increase|bump|edit|add (it|this|them) to) the baseline\b", re.IGNORECASE),
    re.compile(r"per-file-ignores|extend-exclude|\.eslintignore|\bignorePatterns\b", re.IGNORECASE),
)


def load_guidance(kit_dir: Path, repo_guidance: dict[str, str]) -> dict[str, str]:
    kit_table = json.loads((kit_dir / GUIDANCE_NAME).read_text(encoding="utf-8"))
    return {**{str(rule): str(text) for rule, text in kit_table.items()}, **repo_guidance}


def _family_entry(table: dict[str, str], rule: str) -> str | None:
    prefixes = [key[: -len(FAMILY_MARK)] for key in table if key.endswith(FAMILY_MARK)]
    matching = [prefix for prefix in prefixes if rule.startswith(prefix)]
    return table[max(matching, key=len) + FAMILY_MARK] if matching else None


def entry_for(table: dict[str, str], rule: str) -> str | None:
    """The table's guidance for a rule: its own entry, else its family's, else None."""
    return table.get(rule) or _family_entry(table, rule)


def guidance_for(table: dict[str, str], rule: str) -> str:
    return entry_for(table, rule) or MISSING_GUIDANCE.format(rule=rule)


def suggests_suppression(text: str) -> bool:
    """Whether a guidance text points at hiding the finding: a suppression comment, an ignore list, the baseline."""
    return any(pattern.search(text) is not None for pattern in SUPPRESSION_ADVICE)
