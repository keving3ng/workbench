"""Run the kit's own checkers over a repo: SLOP001 to SLOP005 on Python files, SLOP001 on shell, YAML, Dockerfiles."""

from __future__ import annotations

from pathlib import Path

from sloplib import linecheck, pychecks
from sloplib.config import RepoConfig
from sloplib.findings import Finding
from sloplib.pymodules import ModuleResolver
from sloplib.repofiles import is_under, repo_files

PYTHON_SUFFIX = ".py"
LINE_RULES = (pychecks.COMMENT_TICKET,)


def _read(root: Path, path: str) -> str:
    """Undecodable bytes are replaced: a comment check must not crash on one odd file."""
    return (root / path).read_text(encoding="utf-8", errors="replace")


def _line_findings(root: Path, path: str, config: RepoConfig) -> list[Finding]:
    prefixes = config.rules.ticket_prefixes
    found = linecheck.unticketed_markers(_read(root, path), prefixes)
    return [
        Finding(path, line, pychecks.COMMENT_TICKET, pychecks.marker_message(marker, prefixes))
        for line, marker in found
    ]


def other_file_findings(root: Path, config: RepoConfig) -> list[Finding]:
    """SLOP001 in every shell, YAML and Dockerfile of the repo, whatever languages the config lints."""
    findings: list[Finding] = []
    for path in repo_files(root):
        if linecheck.is_line_checked(path):
            findings.extend(_line_findings(root, path, config))
    return findings


def python_findings(root: Path, config: RepoConfig) -> list[Finding]:
    py_paths = config.py_paths or ()
    resolver = ModuleResolver(root, py_paths)
    findings: list[Finding] = []
    for path in repo_files(root):
        if path.endswith(PYTHON_SUFFIX) and is_under(path, py_paths):
            findings.extend(pychecks.check_source(path, _read(root, path), config.rules, resolver))
    return findings
