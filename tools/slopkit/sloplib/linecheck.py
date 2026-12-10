"""SLOP001 outside the linted languages: shortcut markers in the # comments of shell, YAML and Dockerfiles."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from sloplib.markers import find_marker
from sloplib.rulesettings import has_ticket

COMMENT = re.compile(r"(?:^|\s)#(.*)$")
SHEBANG = "#!"
SUFFIXES = (".sh", ".bash", ".zsh", ".yml", ".yaml", ".dockerfile")
DOCKERFILE = "dockerfile"


def is_line_checked(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return name.endswith(SUFFIXES) or name.startswith(DOCKERFILE)


def unticketed_markers(text: str, prefixes: tuple[str, ...]) -> list[tuple[int, str]]:
    """(line, marker) for each # comment that admits a shortcut without a ticket id."""
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        comment = None if line.startswith(SHEBANG) else COMMENT.search(line)
        marker = None if comment is None else find_marker(comment.group(1))
        if marker is not None and not has_ticket(comment.group(1), prefixes):
            found.append((number, marker))
    return found
