from __future__ import annotations

import re

UPPER_CASE_TAG = re.compile(r"\b(TODO|HACK|XXX)\b")
LOWER_CASE_TAG = re.compile(r"\b(todo|hack|xxx)(?=\s*[:(])", re.IGNORECASE)
PHRASE = re.compile(r"\b(fixme|for now|temporarily|workaround|stopgap|quick fix)\b", re.IGNORECASE)
MARKERS = (UPPER_CASE_TAG, LOWER_CASE_TAG, PHRASE)


def find_marker(text: str) -> str | None:
    for pattern in MARKERS:
        found = pattern.search(text)
        if found is not None:
            return found.group(0)
    return None
