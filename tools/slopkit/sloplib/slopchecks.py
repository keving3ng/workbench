from __future__ import annotations

from pathlib import Path

from sloplib import linecheck, linecomments, pychecks
from sloplib.config import RepoConfig
from sloplib.findings import Finding
from sloplib.pymodules import ModuleResolver
from sloplib.repofiles import is_under, repo_files

PYTHON_SUFFIX = ".py"
LINE_RULES = (pychecks.COMMENT_TICKET, pychecks.NO_COMMENT)


def _read(root: Path, path: str) -> str:
    return (root / path).read_text(encoding="utf-8", errors="replace")


def _line_findings(root: Path, path: str, config: RepoConfig) -> list[Finding]:
    prefixes = config.rules.ticket_prefixes
    text = _read(root, path)
    banned = [pychecks.no_comment_finding(path, line) for line, _ in linecomments.comments(path, text)]
    return banned + [
        Finding(path, line, pychecks.COMMENT_TICKET, pychecks.marker_message(marker, prefixes))
        for line, marker in linecheck.unticketed_markers(text, prefixes)
    ]


def other_file_findings(root: Path, config: RepoConfig) -> list[Finding]:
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
