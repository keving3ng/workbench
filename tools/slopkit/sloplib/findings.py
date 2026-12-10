"""One lint finding, and the per-file per-rule counts the baseline is built from."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

Counts = dict[str, dict[str, int]]

VENDORED_KIT_PREFIX = "tools/slopkit/"


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str


def relative_path(root: Path, filename: str) -> str:
    """Posix path relative to the repo root; files outside the root keep their absolute path."""
    resolved = (root / filename).resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_posix()


def is_vendored_kit(finding: Finding) -> bool:
    return finding.path.startswith(VENDORED_KIT_PREFIX)


def count_findings(findings: list[Finding]) -> Counts:
    counts: Counts = {}
    for finding in findings:
        per_rule = counts.setdefault(finding.path, {})
        per_rule[finding.rule] = per_rule.get(finding.rule, 0) + 1
    return counts


def total(counts: Counts) -> int:
    return sum(sum(per_rule.values()) for per_rule in counts.values())


def totals_by_rule(counts: Counts) -> dict[str, int]:
    totals: dict[str, int] = {}
    for per_rule in counts.values():
        for rule, count in per_rule.items():
            totals[rule] = totals.get(rule, 0) + count
    return totals
