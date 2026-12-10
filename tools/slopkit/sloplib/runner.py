"""Gather findings and enabled rules from every tool the repo's config turns on."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sloplib import eslint_tool, pychecks, ruff_tool, slopchecks, tsconfig
from sloplib.config import RepoConfig, load_config
from sloplib.findings import Finding, is_vendored_kit
from sloplib.guidance import load_guidance
from sloplib.manifest import VERSIONS_NAME


@dataclass(frozen=True)
class Context:
    root: Path
    kit_dir: Path
    config: RepoConfig
    versions: dict[str, Any]
    guidance: dict[str, str]

    @property
    def kit_version(self) -> str:
        return str(self.versions["kit_version"])


def load_context(root: Path, kit_dir: Path) -> Context:
    config = load_config(root)
    versions = json.loads((kit_dir / VERSIONS_NAME).read_text(encoding="utf-8"))
    return Context(root, kit_dir, config, versions, load_guidance(kit_dir, config.guidance))


def collect_findings(context: Context) -> list[Finding]:
    """Every finding in the repo, sorted. The vendored kit itself is guarded by self-check, not linted."""
    config = context.config
    findings: list[Finding] = []
    if config.ts_paths is not None:
        findings.extend(eslint_tool.lint(context.root, config.ts_paths, context.versions))
        findings.extend(tsconfig.strict_findings(context.root, config.tsconfig))
    if config.py_paths is not None:
        findings.extend(ruff_tool.lint(context.root, config.py_paths, context.versions))
        findings.extend(slopchecks.python_findings(context.root, config))
    findings.extend(slopchecks.other_file_findings(context.root, config))
    return sorted(finding for finding in findings if not is_vendored_kit(finding))


def enabled_rules(context: Context) -> set[str]:
    config = context.config
    enabled: set[str] = set()
    if config.ts_paths is not None:
        enabled |= eslint_tool.enabled_rules(context.root, config.ts_paths, context.versions)
        enabled |= set(tsconfig.RUNNER_RULES)
    if config.py_paths is not None:
        enabled |= ruff_tool.enabled_rules(context.root, config.py_paths, context.versions)
        enabled |= set(pychecks.PYTHON_RULES)
    return enabled | set(slopchecks.LINE_RULES)


def autofix(context: Context) -> None:
    config = context.config
    if config.ts_paths is not None:
        eslint_tool.autofix(context.root, config.ts_paths, context.versions)
    if config.py_paths is not None:
        ruff_tool.autofix(context.root, config.py_paths, context.versions)
