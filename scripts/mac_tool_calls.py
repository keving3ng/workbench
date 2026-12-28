import json
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

NOTICE = re.compile(r'<task-notification>\s*<task-id>([\w-]+)</task-id>')
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?\n\s*\1\b", re.S)
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S)
SPLIT = re.compile(r'&&|\|\||[;|\n]|\$\(|\(|\)')
WRAPPERS = re.compile(
    r'^\s*(?:(?:\w+=\S*|nice(?:\s+-n\s*-?\d+)?|lockf(?:\s+-\w+(?:\s+\d+)?)*\s+\S+|timeout\s+\S+|time|nohup|env'
    r'|command|exec|caffeinate(?:\s+-\w+)*|npx(?:\s+--?\w+)*|uv run|then|do|else|if|while|until|!|\{)\s+)*'
)
SHELL = re.compile(r"\b(?:ba|z)?sh\s+-l?c\s+(['\"])(.*?)(?<!\\)\1", re.S)
GIT_FOLDER = re.compile(r'^git\s+-C\s+\S+')
LOCK = re.compile(r'\blockf\b(?:\s+-\w+(?:\s+\d+)?)*\s+(\S+)')
WAIT = re.compile(
    r'(^|[;&|\n(]\s*|\bdo\s+)sleep\s+\d|\bgh\s+run\s+watch|\bgh\s+pr\s+checks\b[^\n]*--watch'
    r'|\buntil\b[^\n]*[;\n]\s*do\b'
)
SHELL_KINDS = tuple((kind, re.compile(pattern)) for kind, pattern in (
    ('tests', r'^(pytest|vitest|jest|playwright)\b|^(npm|pnpm|yarn|bun)\s+(test|t\b|run\s+\S*(test|check|e2e|verify))'
              r'|^python3?(\s+-\w)*\s+-m\s+(pytest|unittest)|^(go|cargo|swift|make)\s+test|^node\s+.*--test'
              r'|^(\S*/)?(python3?\s+)?\S*test\S*\.(sh|py)\b|^xcodebuild\b.*\btest\b'),
    ('build', r'^(npm|pnpm|yarn|bun)\s+(ci|install|i\b|run)'
              r'|^(tsc|eslint|ruff|mypy|knip|vite|xcodebuild|brew|pip3?|make|cargo)\b'
              r'|^uv\s+(sync|pip|venv)|^python3?\s+\S*slop\.py'),
    ('other', r'^(ffmpeg|ffprobe|yt-dlp|sips|magick|convert|ssh|scp|rsync)\b'),
    ('docker', r'^(docker|colima|podman)\b'),
    ('other', r'^gh\b'),
    ('git', r'^git\b'),
    ('other', r'^(curl|wget)\b'),
    ('scripts', r'^(python3?|node|tsx|bash|sh|zsh|swift)\b|^\.{0,2}/\S+|^\S+\.(sh|py|mjs|ts)\b'),
    ('search', r'^(ls|cat|rg|grep|fd|find|sed|sd|awk|head|tail|wc|jq|yq|sort|uniq|stat|du|df|diff|difft|sg|scc|cut|tr'
               r'|xargs|echo|printf|cp|mv|rm|mkdir|chmod|touch|ln|tar|zip|unzip|pwd|which|date|ps|lsof|pgrep|kill)\b'),
))
NAPS = re.compile(r'\bsleep\s+(\d+)')
LOOP = re.compile(r'\b(until|while|for)\b[^\n]*[;\n]\s*do\b.*\bsleep\s|\bgh\s+run\s+watch|--watch\b', re.S)
MOSTLY_ASLEEP = 0.5
HUMAN_TOOLS = ('AskUserQuestion', 'ExitPlanMode', 'request_access', 'request_directory', 'suggest_connectors')
WAIT_TOOLS = ('Monitor', 'TaskOutput', 'wait_for_work', 'McpTaskCheck')
MCP_KINDS = {'workbench': 'workbench', 'manta': 'manta', 'keg': 'manta'}


@dataclass
class Logs:
    calls: dict = field(default_factory=dict)
    starts: dict = field(default_factory=dict)
    results: dict = field(default_factory=dict)
    notices: dict = field(default_factory=dict)


@dataclass
class Row:
    kind: str
    agent: tuple
    at: float
    begin: float
    end: float
    lock: str
    background: bool
    background_end: float | None


def stamp(value: object) -> float:
    if isinstance(value, (int, float)):
        return value / 1000
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def add_notices(logs: Logs, text: str, at: float) -> None:
    for task in NOTICE.findall(text):
        logs.notices[task] = min(at, logs.notices.get(task, at))


def add_block(logs: Logs, entry: dict, block: dict, at: float) -> None:
    kind = block.get('type') or ''
    if kind == 'text':
        add_notices(logs, block.get('text', ''), at)
    if kind in ('tool_use', 'server_tool_use'):
        logs.calls.setdefault(block['id'], {
            'name': block['name'], 'at': at, 'input': block.get('input') or {},
            'agent': (entry.get('sessionId'), entry.get('agentId')),
            'message': (entry.get('message') or {}).get('id'),
        })
    if kind.endswith('tool_result') and block.get('tool_use_id'):
        result = entry.get('toolUseResult')
        logs.results.setdefault(block['tool_use_id'], {
            'at': at, 'denied': entry.get('toolDenialKind'),
            'permission': entry.get('permissionDecision') or {},
            'result': result if isinstance(result, dict) else {},
        })


def add_entry(logs: Logs, entry: dict) -> None:
    if entry.get('type') == 'call-started':
        logs.starts.setdefault(entry['toolUseId'], stamp(entry['timestamp']))
        return
    if 'timestamp' not in entry:
        return
    at = stamp(entry['timestamp'])
    content = (entry.get('message') or {}).get('content')
    for text in (entry.get('content'), content, (entry.get('attachment') or {}).get('prompt')):
        if isinstance(text, str):
            add_notices(logs, text, at)
    for block in content if isinstance(content, list) else ():
        if isinstance(block, dict):
            add_block(logs, entry, block, at)


def whole_entries(path: Path) -> Iterator[dict]:
    with path.open(errors='replace') as lines:
        for line in lines:
            if not line.endswith('\n') or not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                print(f'unreadable line in {path}', file=sys.stderr)
                raise RuntimeError(f'tool times not sent: a session log could not be read: {path}') from None


def unreadable(error: OSError) -> None:
    raise RuntimeError(f'tool times not sent: a session log folder could not be read: {error.filename}') from error


def log_files(root: Path) -> list[Path]:
    return [Path(folder) / name for folder, _, names in os.walk(root, onerror=unreadable)
            for name in names if name.endswith('.jsonl')]


def read_logs(root: Path) -> Logs:
    logs = Logs()
    for path in log_files(root):
        for entry in whole_entries(path):
            add_entry(logs, entry)
    return logs


def unquoted(command: str) -> str:
    opened = SHELL.sub(r'; \2 ;', HEREDOC.sub(' ', command))
    return QUOTED.sub(' Q ', opened.replace('\\\n', ' '))


def shell_kind(command: str) -> str:
    segments = [GIT_FOLDER.sub('git', WRAPPERS.sub('', part.strip())) for part in SPLIT.split(unquoted(command))]
    for kind, pattern in SHELL_KINDS:
        if any(pattern.search(segment) for segment in segments):
            return kind
    return 'other'


def split_name(name: str) -> tuple[str, str]:
    if not name.startswith('mcp__'):
        return '', name
    _, server, tool = name.split('__', 2)
    return server, tool


def is_deliberate_wait(call: dict, command: str, seconds: float) -> bool:
    tool = split_name(call['name'])[1]
    if tool in WAIT_TOOLS or (tool == 'computer' and call['input'].get('action') == 'wait'):
        return True
    script = HEREDOC.sub(' ', command)
    if not WAIT.search(script):
        return False
    slept = sum(int(found) for found in NAPS.findall(script))
    return bool(LOOP.search(script)) or slept >= MOSTLY_ASLEEP * seconds


def is_background(call: dict, result: dict) -> bool:
    out = result['result']
    detached = out.get('backgroundTaskId') and not out.get('timedOutAfterMs')
    return bool(call['input'].get('run_in_background') or out.get('isAsync') or detached)


def kind_of(call: dict, result: dict, command: str, seconds: float) -> str:
    server, tool = split_name(call['name'])
    asked = str(result['permission'].get('source', '')).startswith('user') or tool in HUMAN_TOOLS
    if asked or is_background(call, result):
        return ''
    if is_deliberate_wait(call, command, seconds):
        return 'waiting'
    if call['name'] in ('Agent', 'Task'):
        return ''
    if call['name'] == 'Bash':
        return shell_kind(command)
    return 'advisor' if tool == 'advisor' else MCP_KINDS.get(server, 'other')


def row_of(logs: Logs, key: str, earlier: list[float]) -> Row:
    call, result = logs.calls[key], logs.results[key]
    start = logs.starts.get(key)
    exact = start and call['at'] <= start <= result['at']
    begin = start if exact else max([call['at'], *(end for end in earlier if end < result['at'])])
    command = call['input'].get('command', '') if call['name'] == 'Bash' else ''
    locked = LOCK.search(unquoted(command))
    out = result['result']
    background = is_background(call, result)
    finished = logs.notices.get(out.get('backgroundTaskId') or out.get('agentId'))
    return Row(
        kind=kind_of(call, result, command, result['at'] - begin), agent=call['agent'], at=call['at'], begin=begin,
        end=result['at'], lock=Path(locked.group(1)).name if locked else '', background=background,
        background_end=finished if background else None,
    )


def rows_of(logs: Logs) -> list[Row]:
    rows, siblings = [], {}
    for key, call in logs.calls.items():
        result = logs.results.get(key)
        if not result:
            continue
        earlier = siblings.setdefault((call['agent'], call['message']), [])
        if logs.starts.get(key):
            earlier.append(result['at'])
        if not result['denied']:
            rows.append(row_of(logs, key, earlier))
    return rows
