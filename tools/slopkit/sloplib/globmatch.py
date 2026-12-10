"""The one glob dialect of slop.config.json (timers.allow, layers, only_in), shared with eslint/rules/glob.js.

  **/  any number of directories (also none)     **  anything, across directories
  *    anything inside one path segment          ?   one character inside a segment

Paths are relative to the repo root with forward slashes. tests/fixtures/glob-cases.json is the contract.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

GLOB_TOKEN = re.compile(r"\*\*/|\*\*|\*|\?")
TOKEN_PATTERNS = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}


def glob_to_regex(glob: str) -> re.Pattern[str]:
    pieces = []
    position = 0
    for token in GLOB_TOKEN.finditer(glob):
        pieces.append(re.escape(glob[position:token.start()]))
        pieces.append(TOKEN_PATTERNS[token.group()])
        position = token.end()
    pieces.append(re.escape(glob[position:]))
    return re.compile("".join(pieces))


def matches_any_glob(relative_path: str, globs: Iterable[str]) -> bool:
    return any(glob_to_regex(glob).fullmatch(relative_path) is not None for glob in globs)
