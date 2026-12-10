"""The kit's own Python checkers, SLOP001 to SLOP005: the same rules as the keg ESLint plugin, standard library only.

SLOP001 comment-ticket, SLOP002 no-inline-suppression, SLOP003 no-bare-timers, SLOP004 import-boundary,
SLOP005 restricted-api. Settings come from slop.config.json; the semantics are fixed by tests/fixtures/*-cases.json.
"""

from __future__ import annotations

import ast
from typing import Protocol

from sloplib import boundaries, pycomments
from sloplib.findings import Finding
from sloplib.globmatch import matches_any_glob
from sloplib.markers import find_marker
from sloplib.pyrestrict import reaching_nodes
from sloplib.rulesettings import RuleSettings, has_ticket

COMMENT_TICKET = "SLOP001"
NO_SUPPRESSION = "SLOP002"
NO_BARE_TIMERS = "SLOP003"
IMPORT_BOUNDARY = "SLOP004"
RESTRICTED_API = "SLOP005"
PYTHON_RULES = (COMMENT_TICKET, NO_SUPPRESSION, NO_BARE_TIMERS, IMPORT_BOUNDARY, RESTRICTED_API)
TIMER_NAMES = ("time.sleep", "asyncio.sleep", "threading.Timer", "signal.alarm", "sched")
DYNAMIC_LOADERS = ("importlib.import_module", "importlib.__import__", "importlib.util")
BUILTIN_IMPORT = "__import__"
FIRST_LINE = 1
IMPORTS = (ast.Import, ast.ImportFrom)


class Resolver(Protocol):
    def targets(self, file: str, node: ast.AST) -> list[str]:
        """Repo files that an import statement in `file` loads."""


def marker_message(marker: str, prefixes: tuple[str, ...]) -> str:
    example = f"{prefixes[0] if prefixes else 'PREFIX'}-123"
    return (
        f'This comment says "{marker}" without a ticket id. Fix it now, or file a ticket and put its id here '
        f"({example}). Do not explain a shortcut in a comment."
    )


def _comment_findings(path: str, source: str, tree: ast.AST | None, settings: RuleSettings) -> list[Finding]:
    comments = pycomments.comments(source)
    texts = comments + (pycomments.docstrings(tree) if tree is not None else [])
    findings = []
    for line, text in texts:
        marker = find_marker(text)
        if marker is not None and not has_ticket(text, settings.ticket_prefixes):
            findings.append(Finding(path, line, COMMENT_TICKET, marker_message(marker, settings.ticket_prefixes)))
    for line, text in comments:
        kind = pycomments.suppression_kind(text)
        if kind is not None:
            message = (
                f"`# {kind}` comments are not allowed, even with a reason or a ticket. Delete the comment and fix "
                "the code it was hiding. If the rule is wrong for this repo, change the ruff config in a separate "
                "change that Kevin merges."
            )
            findings.append(Finding(path, line, NO_SUPPRESSION, message))
    return findings


def _timer_findings(path: str, tree: ast.AST, settings: RuleSettings) -> list[Finding]:
    if matches_any_glob(path, settings.timers_allow):
        return []
    findings = []
    for name in TIMER_NAMES:
        message = (
            f"{name}: a timer here hides an ordering problem. Wait for the event that signals readiness. "
            f"Real scheduling and retry go through {settings.timers_use_instead}."
        )
        findings.extend(Finding(path, node.lineno, NO_BARE_TIMERS, message) for node in reaching_nodes(tree, name))
    return findings


def _allowed_layers(from_layer: boundaries.Layer, settings: RuleSettings) -> str:
    allowed = [layer for layer in settings.layers if layer["name"] in from_layer.get("may_import", [])]
    described = [f"{layer['name']} ({', '.join(boundaries.globs_of(layer['files']))})" for layer in allowed]
    return ", ".join(described) or "no other layer"


def _target_problem(from_layer: boundaries.Layer, target: str, settings: RuleSettings) -> str | None:
    source, target_layer = from_layer["name"], boundaries.layer_of(target, settings.layers)
    if target_layer is None:
        if not settings.must_assign_files:
            return None
        return (
            f"{target} is in no layer, so {source} may not import it. Move it under the files of a layer {source} "
            "may import. A new layer is a lint config change that Kevin merges on its own."
        )
    if boundaries.import_verdict(from_layer, target_layer) != boundaries.DENIED:
        return None
    other = target_layer["name"]
    return (
        f"{source} may not import {other}. {source} may import: {_allowed_layers(from_layer, settings)}. Move the "
        f"code both need into a layer {source} may import, or call {other} through one. Do not add {other} to "
        "may_import to make this pass."
    )


def _layer_findings(path: str, tree: ast.AST, settings: RuleSettings, resolver: Resolver) -> list[Finding]:
    if not settings.layers:
        return []
    from_layer = boundaries.layer_of(path, settings.layers)
    if from_layer is None:
        message = (
            "This file is in no layer. Move it under a layer's files in slop.config.json. A new layer is a lint "
            "config change that Kevin merges on its own."
        )
        return [Finding(path, FIRST_LINE, IMPORT_BOUNDARY, message)] if settings.must_assign_files else []
    findings = []
    for node in ast.walk(tree):
        problems = [_target_problem(from_layer, target, settings) for target in resolver.targets(path, node)]
        findings.extend(Finding(path, node.lineno, IMPORT_BOUNDARY, problem) for problem in problems if problem)
    return findings


def _dynamic_load_nodes(tree: ast.AST) -> list[tuple[ast.AST, str]]:
    found = [(node, name) for name in DYNAMIC_LOADERS for node in reaching_nodes(tree, name)]
    builtin = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == BUILTIN_IMPORT]
    return found + [(node, BUILTIN_IMPORT) for node in builtin]


def _restricted_findings(path: str, tree: ast.AST, settings: RuleSettings) -> list[Finding]:
    entries = [entry for entry in settings.restricted_apis if not boundaries.is_allowed_here(entry, path)]
    if not entries:
        return []
    findings = []
    for entry in entries:
        only_in = ", ".join(entry.get("only_in", [])) or "no file"
        match, use_instead, ticket = entry["match"], entry["use_instead"], entry["ticket"]
        message = f"{match} is only allowed in {only_in}. Use {use_instead} instead. ({ticket})"
        nodes = reaching_nodes(tree, match)
        findings.extend(Finding(path, node.lineno, RESTRICTED_API, message) for node in nodes)
    for node, how in _dynamic_load_nodes(tree):
        message = (
            f"{how} loads a module in a way this check cannot read, and restricted_apis apply to this file. "
            "Load modules with a plain import statement."
        )
        findings.append(Finding(path, node.lineno, RESTRICTED_API, message))
    return findings


def _parse(source: str) -> ast.AST | None:
    """None for a file Python cannot parse; ruff reports that as ruff/invalid-syntax."""
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def check_source(path: str, source: str, settings: RuleSettings, resolver: Resolver) -> list[Finding]:
    """Every SLOP finding in one Python file. `path` is relative to the repo root."""
    tree = _parse(source)
    findings = _comment_findings(path, source, tree, settings)
    if tree is None:
        return findings
    findings += _timer_findings(path, tree, settings)
    findings += _layer_findings(path, tree, settings, resolver)
    return findings + _restricted_findings(path, tree, settings)
