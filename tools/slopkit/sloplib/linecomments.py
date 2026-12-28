from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

YAML_SUFFIXES = (".yml", ".yaml")
DOCKERFILE = "dockerfile"
SHEBANG = "#!"
DOCKER_DIRECTIVE = re.compile(r"^#\s*(?:syntax|escape|check)\s*=")
HEREDOC = re.compile(r"<<(?!<)-?\s*\\?(['\"]?)([A-Za-z_][\w.-]*)\1")
BLOCK_SCALAR = re.compile(r"^(\s*(?:-\s+)?)([\w.-]+):\s+[|>][0-9+-]*\s*(?:#.*)?$")
SHELL_KEYS = ("run", "script", "before_script", "after_script", "command", "entrypoint")
CLOSERS = {"'": "'", '"': '"', "$'": "'", "((": "))", "$(": ")", "${": "}", "(": ")"}
LITERAL = ("'", "$'")
CODE = ("", "(", "$(")
SHELL_OPENERS = (("$((", "(("), ("((", "(("), ("$(", "$("), ("${", "${"), ("$'", "$'"), ("(", "("), ("'", "'"), ('"', '"'))
QUOTED_OPENERS = (("$((", "(("), ("$(", "$("))
SHELL_COMMENT_AFTER = " \t;&"
YAML_QUOTE_AFTER = " \t:[{,-"


@dataclass
class Scan:
    is_yaml: bool
    open: list[str] = field(default_factory=list)
    heredocs: list[str] = field(default_factory=list)

    @property
    def top(self) -> str:
        return self.open[-1] if self.open else ""


@dataclass
class Block:
    indent: int
    shell: Scan | None


def _starts_comment(line: str, index: int, scan: Scan) -> bool:
    if line[index] != "#" or scan.top not in CODE:
        return False
    before = " \t" if scan.is_yaml else SHELL_COMMENT_AFTER
    return index == 0 or line[index - 1] in before


def _opener(line: str, index: int, scan: Scan) -> tuple[str, str] | None:
    if scan.is_yaml:
        starts = index == 0 or line[index - 1] in YAML_QUOTE_AFTER
        return (line[index], line[index]) if starts and line[index] in "'\"" else None
    openers = QUOTED_OPENERS if scan.top == '"' else SHELL_OPENERS
    return next(((text, name) for text, name in openers if line.startswith(text, index)), None)


def _read_heredoc(line: str, index: int, scan: Scan) -> int:
    found = None if scan.is_yaml or scan.top not in CODE else HEREDOC.match(line, index)
    if found is None or line[index - 1 : index] == "<":
        return index + 1
    scan.heredocs.append(found.group(2))
    return found.end()


def _step(line: str, index: int, scan: Scan) -> int:
    if line[index] == "\\" and scan.top != "'":
        return index + 2
    if scan.open and line.startswith(CLOSERS[scan.top], index):
        return index + len(CLOSERS[scan.open.pop()])
    if scan.top in LITERAL:
        return index + 1
    opened = _opener(line, index, scan)
    if opened is None:
        return _read_heredoc(line, index, scan)
    scan.open.append(opened[1])
    return index + len(opened[0])


def _comment_in(line: str, scan: Scan) -> str | None:
    index = 0
    while index < len(line):
        if _starts_comment(line, index, scan):
            return line[index:]
        index = _step(line, index, scan)
    return None


def _shell_comment(line: str, scan: Scan) -> str | None:
    if not scan.heredocs:
        return _comment_in(line, scan)
    if line.strip() == scan.heredocs[0]:
        scan.heredocs.pop(0)
    return None


def _block_after(line: str) -> Block | None:
    found = BLOCK_SCALAR.match(line)
    if found is None:
        return None
    shell = Scan(is_yaml=False) if found.group(2) in SHELL_KEYS else None
    return Block(len(found.group(1)), shell)


def _is_inside(line: str, block: Block) -> bool:
    return not line.strip() or len(line) - len(line.lstrip()) > block.indent


def _is_directive(number: int, line: str, is_dockerfile: bool) -> bool:
    if number == 1 and line.startswith(SHEBANG):
        return True
    return is_dockerfile and DOCKER_DIRECTIVE.match(line) is not None


def comments(path: str, text: str) -> list[tuple[int, str]]:
    name = PurePosixPath(path).name.lower()
    scan = Scan(is_yaml=name.endswith(YAML_SUFFIXES))
    is_dockerfile = name.startswith(DOCKERFILE) or name.endswith(f".{DOCKERFILE}")
    block: Block | None = None
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        if block is not None and _is_inside(line, block):
            comment = None if block.shell is None else _shell_comment(line, block.shell)
        elif _is_directive(number, line, is_dockerfile):
            continue
        else:
            comment = _shell_comment(line, scan)
            block = _block_after(line) if scan.is_yaml else None
        if scan.is_yaml:
            scan.open.clear()
        if comment is not None:
            found.append((number, comment))
    return found
