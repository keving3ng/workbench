"""Layer and restricted-API semantics, shared with eslint/rules/boundaries.js.

tests/fixtures/boundary-cases.json is the contract: both implementations must give those verdicts.
"""

from __future__ import annotations

from typing import Any

from sloplib.globmatch import matches_any_glob

Layer = dict[str, Any]
SOURCE_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".py")
INDEX_FILES = (*(f"/index{extension}" for extension in SOURCE_EXTENSIONS[:-1]), "/__init__.py")
NODE_SCHEME = "node:"
ALLOWED = "allowed"
DENIED = "denied"
UNASSIGNED = "unassigned"


def globs_of(value: object) -> list[str]:
    return list(value) if isinstance(value, list) else [str(value)]


def _in_layer(relative_path: str, layer: Layer) -> bool:
    """Layer globs match without regard to letter case: src/Web and src/web are one directory on macOS."""
    globs = [glob.lower() for glob in globs_of(layer["files"])]
    return matches_any_glob(relative_path.lower(), globs)


def layer_of(relative_path: str, layers: tuple[Layer, ...]) -> Layer | None:
    """A file belongs to the first layer whose `files` matches it."""
    return next((layer for layer in layers if _in_layer(relative_path, layer)), None)


def _without_extension(target: str) -> str:
    for extension in SOURCE_EXTENSIONS:
        if target.lower().endswith(extension):
            return target[: -len(extension)]
    return target


def import_candidates(target: str) -> list[str]:
    """An import names a file without its extension, or a directory. These are the files it can mean."""
    stem = _without_extension(target)
    return [target, *(stem + extension for extension in SOURCE_EXTENSIONS), *(target + index for index in INDEX_FILES)]


def layer_of_import(target: str, layers: tuple[Layer, ...]) -> Layer | None:
    candidates = import_candidates(target)
    return next((layer for layer in layers if any(_in_layer(path, layer) for path in candidates)), None)


def import_verdict(from_layer: Layer | None, target_layer: Layer | None) -> str:
    """allowed, denied, or unassigned when the importing file or the target is in no layer."""
    if from_layer is None or target_layer is None:
        return UNASSIGNED
    is_same = from_layer["name"] == target_layer["name"]
    return ALLOWED if is_same or target_layer["name"] in from_layer.get("may_import", []) else DENIED


def _without_node_scheme(name: str) -> str:
    return name.removeprefix(NODE_SCHEME)


def module_matches(match: str, source: str) -> bool:
    """A restricted module matches itself and its subpaths, with or without "node:"."""
    wanted, actual = _without_node_scheme(match), _without_node_scheme(source)
    return actual == wanted or actual.startswith(f"{wanted}/")


def is_allowed_here(entry: dict[str, Any], relative_path: str) -> bool:
    return matches_any_glob(relative_path, entry.get("only_in", []))
