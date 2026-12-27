import json
import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from scripts.mac_counters import MALFORMED, daily_counters, is_wait, prompt_band, skip
from workbench.client import request
from workbench.spend import TOKEN_COLUMNS, ZONE

CLAUDE_TRANSCRIPTS = Path('~/.claude/projects').expanduser()
CODEX_HOME = Path('~/.codex').expanduser()
OPENROUTER_RUNS = Path('~/code/or-runner/runs').expanduser()
CODEX_FOLDERS = ('sessions', 'archived_sessions')
SYNTHETIC_MODEL = '<synthetic>'
BATCH = 1000


def toronto(moment: datetime) -> str:
    return moment.astimezone(ZONE).date().isoformat()


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def entries(path: Path, marker: str) -> Iterator[dict]:
    with path.open(errors='replace') as lines:
        for line in lines:
            if marker not in line or not line.endswith('\n'):
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                print(f'skipped an unreadable line in {path}', file=sys.stderr)


def claude_call(model: str, usage: dict, at: datetime) -> dict:
    written = usage.get('cache_creation_input_tokens') or 0
    hour = (usage.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0
    return {
        'source': 'mac_claude', 'model': model, 'at': at, 'fast': usage.get('speed') == 'fast',
        'input_tokens': usage.get('input_tokens') or 0,
        'output_tokens': usage.get('output_tokens') or 0,
        'cache_write_5m_tokens': written - hour,
        'cache_write_1h_tokens': hour,
        'cache_read_tokens': usage.get('cache_read_input_tokens') or 0,
        'web_searches': (usage.get('server_tool_use') or {}).get('web_search_requests') or 0,
    }


def calls_of_entry(entry: dict, sub: bool) -> Iterator[tuple[tuple, dict]]:
    message = entry.get('message')
    if entry.get('type') != 'assistant' or not isinstance(message, dict) or not entry.get('timestamp'):
        return
    usage, model = message.get('usage'), message.get('model')
    if not usage or not model or model == SYNTHETIC_MODEL:
        return
    at = parse_time(entry['timestamp'])
    key = (message.get('id'), entry.get('requestId'))
    content = message.get('content')
    waits = any(is_wait(block) for block in content) if isinstance(content, list) else False
    yield key, {**claude_call(model, usage, at), 'sub': sub, 'kind': 'message', 'waits': waits}
    for index, step in enumerate(usage.get('iterations') or []):
        if step.get('type') != 'message' and step.get('model'):
            kind = 'advisor' if step.get('type') == 'advisor_message' else 'other'
            yield (*key, index), {**claude_call(step['model'], step, at), 'sub': sub, 'kind': kind, 'waits': False}


def merge_call(seen: dict[tuple, dict], key: tuple, call: dict) -> None:
    old = seen.get(key)
    if old is None:
        seen[key] = call
        return
    latest = call if call['output_tokens'] > old['output_tokens'] else old
    seen[key] = {**latest, 'at': min(old['at'], call['at']), 'sub': old['sub'] and call['sub'],
                 'waits': old['waits'] or call['waits']}


def claude_calls(root: Path) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for path in root.glob('**/*.jsonl'):
        sub = 'subagents' in path.relative_to(root).parts
        for entry in entries(path, '"usage"'):
            try:
                found = list(calls_of_entry(entry, sub))
            except MALFORMED:
                skip(path, 'line')
                continue
            for key, call in found:
                merge_call(seen, key, call)
    return list(seen.values())


def codex_call(model: str, usage: dict, at: datetime) -> dict:
    cached = usage.get('cached_input_tokens') or 0
    written = usage.get('cache_write_input_tokens') or 0
    return {
        'source': 'mac_codex', 'model': model, 'at': at, 'fast': False,
        'input_tokens': max((usage.get('input_tokens') or 0) - cached - written, 0),
        'output_tokens': usage.get('output_tokens') or 0,
        'cache_write_5m_tokens': written,
        'cache_write_1h_tokens': 0,
        'cache_read_tokens': cached,
        'web_searches': 0,
    }


def codex_session(path: Path) -> Iterator[tuple[tuple, dict]]:
    model, total = 'unknown', None
    for entry in entries(path, '"type"'):
        payload = entry.get('payload') or {}
        if entry.get('type') == 'turn_context':
            model = payload.get('model') or model
            continue
        info = payload.get('info') if payload.get('type') == 'token_count' else None
        if not info or info.get('total_token_usage') == total:
            continue
        total = info['total_token_usage']
        key = (entry['timestamp'], json.dumps(total, sort_keys=True))
        yield key, codex_call(model, info['last_token_usage'], parse_time(entry['timestamp']))


def codex_calls(home: Path) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for folder in CODEX_FOLDERS:
        for path in (home / folder).glob('**/*.jsonl'):
            seen.update(codex_session(path))
    return list(seen.values())


def openrouter_calls(root: Path) -> Iterator[dict]:
    for path in root.glob('*/cost.jsonl'):
        for entry in entries(path, '"usage"'):
            usage = entry.get('usage') or {}
            cached = (usage.get('input_tokens_details') or {}).get('cached_tokens') or 0
            at = datetime.fromtimestamp(entry['t'], ZONE)
            yield {**codex_call(entry['model'], {**usage, 'cached_input_tokens': cached}, at),
                   'source': 'openrouter', 'paid_usd': usage.get('cost') or 0.0}


def daily_rows(calls: list[dict]) -> list[dict]:
    rows: dict[tuple, dict] = {}
    for call in calls:
        key = (toronto(call['at']), call['source'], call['model'], prompt_band(call), call['fast'])
        row = rows.setdefault(key, {
            **dict(zip(('day', 'source', 'model', 'prompt_band', 'fast'), key, strict=True)),
            **dict.fromkeys((*TOKEN_COLUMNS, 'web_searches', 'requests'), 0),
        })
        for column in (*TOKEN_COLUMNS, 'web_searches'):
            row[column] += call[column]
        row['requests'] += 1
        if 'paid_usd' in call:
            row['paid_usd'] = row.get('paid_usd', 0.0) + call['paid_usd']
    return [rows[key] for key in sorted(rows)]


def spend_body(claude: Path = CLAUDE_TRANSCRIPTS, codex: Path = CODEX_HOME,
               openrouter: Path = OPENROUTER_RUNS, today: str | None = None) -> dict:
    claude_found = claude_calls(claude)
    if not claude_found:
        raise RuntimeError(f'no Claude usage found in {claude}')
    return {
        'rows': daily_rows([*claude_found, *codex_calls(codex), *openrouter_calls(openrouter)]),
        'counters': daily_counters(claude_found, claude, today or toronto(datetime.now(ZONE))),
    }


def main() -> None:
    body = spend_body()
    if '--dry-run' in sys.argv:
        print(json.dumps(body))
        return
    for start in range(0, len(body['rows']), BATCH):
        counters = {'counters': body['counters']} if start == 0 else {}
        print(json.dumps(request('POST', '/api/okr/spend-usage',
                                 {'rows': body['rows'][start:start + BATCH], **counters})))


if __name__ == '__main__':
    main()
