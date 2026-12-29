#!/usr/bin/env python3
import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.claim_cache import write_private

DEFAULT_SERVER = 'workbench'
DEFAULT_OVERSIZE = 10000
TOP_FINDINGS = 15
MESSAGE_WIDTH = 120
PER_THOUSAND = 1000
COUNT_NAMES = ('transcripts', 'sessions', 'calls', 'errors', 'retries', 'oversized', 'workarounds')
SECRETISH = re.compile(r'[A-Za-z0-9_\-+/=]{24,}')
VOLATILE = re.compile(r'\b[A-Z][A-Z0-9]*-S?\d+\b|\b[0-9a-f]{7,40}\b|\d+(?:\.\d+)?')
WORKAROUNDS = (
    ('curl-api', re.compile(r'\b(?:curl|wget|httpie|http)\b[^\n]*(?::8402|/api/)')),
    ('wb-cli', re.compile(r'\bpython3?\s+(?:\S*/)?scripts/wb\.py\b|\bpython3?\s+-m\s+workbench\.client\b')),
    ('sqlite-direct', re.compile(r'\bsqlite3\b[^\n]*workbench[^\n]*\.(?:db|sqlite3?)\b')),
)


def parse_time(value: str) -> datetime:
    moment = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def result_text(block: dict) -> str:
    content = block.get('content')
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(part.get('text', '') for part in content if isinstance(part, dict))
    return ''


def error_message(text: str) -> str:
    line = next((row.strip() for row in text.splitlines() if row.strip()), '(empty)')
    line = VOLATILE.sub('N', SECRETISH.sub('…', line))
    return ' '.join(line.split())[:MESSAGE_WIDTH]


def blocks(entry: dict) -> list[dict]:
    message = entry.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def entries(path: Path, since: datetime, until: datetime) -> list[tuple[str, dict]]:
    found = []
    with path.open(encoding='utf-8', errors='replace') as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get('type') not in ('assistant', 'user'):
                continue
            try:
                moment = parse_time(str(entry.get('timestamp', '')))
            except ValueError:
                continue
            if since <= moment < until:
                found.extend((entry['type'], block) for block in blocks(entry))
    return found


class Tally:
    def __init__(self, server: str, oversize: int) -> None:
        self.prefix = f'mcp__{server}__'
        self.oversize = oversize
        self.counts = Counter()
        self.findings = Counter()
        self.tools = Counter()

    def session(self, items: list[tuple[str, dict]]) -> None:
        pending, last = {}, None
        calls_before = self.counts['calls']
        for kind, block in items:
            if kind == 'assistant' and block.get('type') == 'tool_use':
                self.call(block, pending, last)
            elif kind == 'user' and block.get('type') == 'tool_result' and block.get('tool_use_id') in pending:
                tool = pending.pop(block.get('tool_use_id'))
                last = (tool, self.outcome(tool, block))
        if self.counts['calls'] > calls_before:
            self.counts['sessions'] += 1

    def call(self, block: dict, pending: dict, last: tuple[str, bool] | None) -> None:
        name = str(block.get('name', ''))
        if name == 'Bash':
            self.bash(str((block.get('input') or {}).get('command', '')))
        if not name.startswith(self.prefix):
            return
        tool = name.removeprefix(self.prefix)
        pending[block.get('id')] = tool
        self.counts['calls'] += 1
        self.tools[tool] += 1
        if last == (tool, True):
            self.counts['retries'] += 1
            self.findings[f'retry: {tool}'] += 1

    def outcome(self, tool: str, block: dict) -> bool:
        text = result_text(block)
        if len(text) > self.oversize:
            self.counts['oversized'] += 1
            self.findings[f'oversized: {tool}'] += 1
        if block.get('is_error'):
            self.counts['errors'] += 1
            self.findings[f'error: {tool}: {error_message(text)}'] += 1
            return True
        return False

    def bash(self, command: str) -> None:
        for name, pattern in WORKAROUNDS:
            if pattern.search(command):
                self.counts['workarounds'] += 1
                self.findings[f'workaround: {name}'] += 1


def audit(root: Path, since: datetime, until: datetime, server: str, oversize: int) -> dict:
    tally = Tally(server, oversize)
    for path in sorted(root.rglob('*.jsonl')):
        if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) < since:
            continue
        items = entries(path, since, until)
        if items:
            tally.counts['transcripts'] += 1
            tally.session(items)
    return {
        'since': iso(since),
        'until': iso(until),
        'oversize_chars': oversize,
        'counts': {name: tally.counts[name] for name in COUNT_NAMES},
        'tools': dict(tally.tools.most_common()),
        'findings': dict(tally.findings.most_common()),
    }


def rate(counts: dict, name: str) -> float:
    calls = counts.get('calls') or 0
    return round(PER_THOUSAND * (counts.get(name) or 0) / calls, 1) if calls else 0.0


def compare(current: dict, previous: dict | None) -> dict:
    before = (previous or {}).get('counts', {})
    known = set((previous or {}).get('findings', {}))
    rows = []
    for name in COUNT_NAMES:
        row = {'name': name, 'now': current['counts'][name], 'last': before.get(name)}
        if name not in ('transcripts', 'sessions', 'calls'):
            row['per_1000_calls'] = rate(current['counts'], name)
            row['last_per_1000_calls'] = rate(before, name) if before else None
        rows.append(row)
    fresh = [key for key in current['findings'] if key not in known]
    return {'rows': rows, 'new_findings': fresh, 'previous_until': (previous or {}).get('until')}


def cell(value: object) -> str:
    return '–' if value is None else str(value)


def markdown(current: dict, comparison: dict) -> str:
    lines = [
        f"## Workbench tool-use audit {current['since']} to {current['until']}",
        '',
        f"Last run ended {cell(comparison['previous_until'])}. Oversized means a result over "
        f"{current['oversize_chars']} characters.",
        '',
        '| Count | This run | Last run | Per 1000 calls | Last per 1000 |',
        '| --- | --- | --- | --- | --- |',
    ]
    for row in comparison['rows']:
        lines.append(f"| {row['name']} | {row['now']} | {cell(row['last'])} | {cell(row.get('per_1000_calls'))} | "
                     f"{cell(row.get('last_per_1000_calls'))} |")
    lines += ['', '### New findings (not in the last run; search open tickets before filing)', '']
    new = comparison['new_findings'][:TOP_FINDINGS]
    lines += [f"- {current['findings'][key]} × `{key}`" for key in new] or ['- none']
    lines += ['', '### Top findings', '']
    top = list(current['findings'].items())[:TOP_FINDINGS]
    lines += [f'- {count} × `{key}`' for key, count in top] or ['- none']
    lines += ['', '```json', json.dumps({key: current[key] for key in ('since', 'until', 'counts')}), '```']
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Count Workbench MCP use in Claude Code transcripts (read-only).')
    parser.add_argument('--transcripts', default=str(Path.home() / '.claude' / 'projects'))
    parser.add_argument('--state', required=True, help='JSON from the last run; replaced with this run')
    parser.add_argument('--since', help='ISO time; defaults to the end of the last run')
    parser.add_argument('--until', help='ISO time; defaults to now')
    parser.add_argument('--server', default=DEFAULT_SERVER)
    parser.add_argument('--oversize', type=int, default=DEFAULT_OVERSIZE)
    args = parser.parse_args(argv)
    state = Path(args.state).expanduser()
    previous = json.loads(state.read_text(encoding='utf-8')) if state.exists() else None
    since_text = args.since or (previous or {}).get('until')
    if not since_text:
        parser.error('--since is required for the first run (no state file yet)')
    until = parse_time(args.until) if args.until else datetime.now(timezone.utc)
    current = audit(Path(args.transcripts).expanduser(), parse_time(since_text), until, args.server, args.oversize)
    sys.stdout.write(markdown(current, compare(current, previous)))
    write_private(state, current)
    return 0


if __name__ == '__main__':
    sys.exit(main())
