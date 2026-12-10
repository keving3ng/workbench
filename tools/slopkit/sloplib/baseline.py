"""The ratchet baseline: counts per file per rule that may only go down."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sloplib.findings import Counts

BASELINE_NAME = "slop-baseline.json"


class BaselineError(Exception):
    """slop-baseline.json is unreadable or a baseline command was refused."""


@dataclass(frozen=True)
class Baseline:
    kit_version: str
    rules: tuple[str, ...]
    counts: Counts


@dataclass(frozen=True)
class Mismatch:
    path: str
    rule: str
    allowed: int
    found: int


def _parse_counts(raw: object) -> Counts:
    if not isinstance(raw, dict):
        raise BaselineError(f"{BASELINE_NAME}: counts must be an object")
    counts: Counts = {}
    for path, per_rule in raw.items():
        if not isinstance(per_rule, dict) or not all(isinstance(n, int) and n > 0 for n in per_rule.values()):
            raise BaselineError(f"{BASELINE_NAME}: counts for {path} must map rule ids to positive integers")
        counts[str(path)] = {str(rule): int(count) for rule, count in per_rule.items()}
    return counts


def parse_baseline(text: str) -> Baseline:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise BaselineError(f"{BASELINE_NAME} is not valid JSON: {error}") from error
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
        raise BaselineError(f"{BASELINE_NAME} must be an object with kit_version, rules and counts")
    rules = tuple(sorted(str(rule) for rule in raw["rules"]))
    return Baseline(str(raw.get("kit_version")), rules, _parse_counts(raw.get("counts")))


def read_baseline(root: Path) -> Baseline | None:
    path = root / BASELINE_NAME
    if not path.is_file():
        return None
    return parse_baseline(path.read_text(encoding="utf-8"))


def write_baseline(root: Path, baseline: Baseline) -> None:
    document = {"kit_version": baseline.kit_version, "rules": sorted(baseline.rules), "counts": baseline.counts}
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    (root / BASELINE_NAME).write_text(text, encoding="utf-8")


def delete_baseline(root: Path) -> None:
    (root / BASELINE_NAME).unlink(missing_ok=True)


def count_at(counts: Counts, path: str, rule: str) -> int:
    return counts.get(path, {}).get(rule, 0)


def keys_of(counts: Counts) -> set[tuple[str, str]]:
    return {(path, rule) for path, per_rule in counts.items() for rule in per_rule}


def mismatches(allowed: Counts, current: Counts) -> list[Mismatch]:
    """Every (file, rule) whose current count differs from the baseline, in a stable order."""
    differing = []
    for path, rule in sorted(keys_of(allowed) | keys_of(current)):
        allowed_count = count_at(allowed, path, rule)
        found = count_at(current, path, rule)
        if allowed_count != found:
            differing.append(Mismatch(path, rule, allowed_count, found))
    return differing


def from_pairs(pairs: dict[tuple[str, str], int]) -> Counts:
    counts: Counts = {}
    for (path, rule), count in sorted(pairs.items()):
        if count > 0:
            counts.setdefault(path, {})[rule] = count
    return counts


def tightened_counts(allowed: Counts, current: Counts) -> Counts:
    """Lower each entry to the current count and drop zeros. Never raises or adds an entry."""
    pairs = {}
    for path, rule in keys_of(allowed):
        pairs[(path, rule)] = min(count_at(allowed, path, rule), count_at(current, path, rule))
    return from_pairs(pairs)


def counts_with_rule(allowed: Counts, current: Counts, rule: str) -> Counts:
    """The baseline plus the current counts of one newly enabled rule. Other rules are untouched."""
    pairs = {(path, other): count_at(allowed, path, other) for path, other in keys_of(allowed) if other != rule}
    pairs.update({(path, rule): count_at(current, path, rule) for path, found in keys_of(current) if found == rule})
    return from_pairs(pairs)


def counts_after_rename(allowed: Counts, current: Counts, old_path: str, new_path: str) -> Counts:
    """Move a renamed file's entries to its new path, capped at what the new path really has."""
    pairs = {(path, rule): count for path, per_rule in allowed.items() for rule, count in per_rule.items()}
    for rule, count in allowed.get(old_path, {}).items():
        del pairs[(old_path, rule)]
        pairs[(new_path, rule)] = min(count, count_at(current, new_path, rule))
    return from_pairs(pairs)


def counts_without_rule(allowed: Counts, rule: str) -> Counts:
    pairs = {(path, other): count_at(allowed, path, other) for path, other in keys_of(allowed) if other != rule}
    return from_pairs(pairs)
