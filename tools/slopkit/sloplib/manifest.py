"""Hash manifest for a vendored kit copy: build it, and verify a copy against it."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TypedDict

MANIFEST_NAME = "MANIFEST.json"
VERSIONS_NAME = "versions.json"
IGNORED_DIR_NAMES = frozenset({"__pycache__", "node_modules"})
HASH_CHUNK_BYTES = 65536


class Manifest(TypedDict):
    kit_version: str
    files: dict[str, str]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def kit_version(kit_dir: Path) -> str:
    versions = json.loads((kit_dir / VERSIONS_NAME).read_text(encoding="utf-8"))
    return str(versions["kit_version"])


def _is_ignored(relative: Path) -> bool:
    return any(part in IGNORED_DIR_NAMES for part in relative.parts)


def list_files(directory: Path) -> list[str]:
    """Every file under directory as a sorted posix path, without caches or the manifest."""
    found = []
    for path in directory.rglob("*"):
        relative = path.relative_to(directory)
        if not path.is_file() or _is_ignored(relative):
            continue
        if relative.as_posix() == MANIFEST_NAME:
            continue
        found.append(relative.as_posix())
    return sorted(found)


def hash_files(directory: Path, relative_paths: list[str]) -> dict[str, str]:
    return {relative: sha256_of(directory / relative) for relative in relative_paths}


def build_manifest(vendored_dir: Path) -> Manifest:
    files = hash_files(vendored_dir, list_files(vendored_dir))
    return {"kit_version": kit_version(vendored_dir), "files": files}


def write_manifest(vendored_dir: Path) -> Manifest:
    manifest = build_manifest(vendored_dir)
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    (vendored_dir / MANIFEST_NAME).write_text(text, encoding="utf-8")
    return manifest


def read_manifest(vendored_dir: Path) -> Manifest | None:
    path = vendored_dir / MANIFEST_NAME
    if not path.is_file():
        return None
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or not isinstance(loaded.get("files"), dict):
        raise ValueError(f"{path} is not a kit manifest")
    files = {str(key): str(value) for key, value in loaded["files"].items()}
    return {"kit_version": str(loaded.get("kit_version")), "files": files}


def compare_files(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    """Problems as 'kind: path' lines; an empty list means the two file sets are identical."""
    problems = []
    for relative in sorted(expected.keys() | actual.keys()):
        if relative not in actual:
            problems.append(f"missing: {relative}")
        elif relative not in expected:
            problems.append(f"unexpected: {relative}")
        elif expected[relative] != actual[relative]:
            problems.append(f"modified: {relative}")
    return problems


def verify_vendored(vendored_dir: Path) -> list[str]:
    """Check a vendored copy against its own manifest. Works offline."""
    manifest = read_manifest(vendored_dir)
    if manifest is None:
        return [f"missing: {MANIFEST_NAME}"]
    actual = hash_files(vendored_dir, list_files(vendored_dir))
    problems = compare_files(manifest["files"], actual)
    if VERSIONS_NAME in actual and manifest["kit_version"] != kit_version(vendored_dir):
        problems.append(f"modified: {MANIFEST_NAME} (kit_version does not match {VERSIONS_NAME})")
    return problems
