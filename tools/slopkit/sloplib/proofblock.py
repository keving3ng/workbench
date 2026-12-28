from __future__ import annotations

HEADER = "## Proof"
NOT_APPLICABLE = "n/a:"
LINE_NAMES = ("change", "slop", "tests", "red/green", "ui", "live", "not verified")
REQUIRED_BY_CHANGE_TYPE = {
    "code": ("change", "slop", "tests"),
    "fix": ("change", "slop", "tests", "red/green"),
    "ui": ("ui",),
    "runtime": ("live",),
}


def render(lines: dict[str, list[str]]) -> str:
    rendered = [HEADER]
    for name in LINE_NAMES:
        rendered.extend(f"{name}: {value}" for value in lines[name])
    return "\n".join(rendered) + "\n"


def _block_lines(text: str) -> list[str] | None:
    lines = text.splitlines()
    if HEADER not in lines:
        return None
    return lines[lines.index(HEADER) + 1:]


def _values(block: list[str], name: str) -> list[str]:
    prefix = f"{name}:"
    return [line[len(prefix):].strip() for line in block if line.startswith(prefix)]


def _line_problems(block: list[str], name: str, must_apply: bool) -> list[str]:
    values = _values(block, name)
    if not values:
        return [f"missing line `{name}:`"]
    if any(value in ("", NOT_APPLICABLE.rstrip(":"), NOT_APPLICABLE) for value in values):
        return [f"`{name}:` is empty; write what was checked, or `{NOT_APPLICABLE} <reason>`"]
    if must_apply and all(value.startswith(NOT_APPLICABLE) for value in values):
        return [f"`{name}:` may not be n/a for this kind of change"]
    return []


def validate(text: str, change_types: list[str]) -> list[str]:
    block = _block_lines(text)
    if block is None:
        return [f"no `{HEADER}` header"]
    must_apply = {name for kind in change_types for name in REQUIRED_BY_CHANGE_TYPE[kind]}
    problems = []
    for name in LINE_NAMES:
        problems.extend(_line_problems(block, name, name in must_apply))
    return problems
