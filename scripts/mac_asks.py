import json
import re
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.ask_words import ask_in, is_same_ask
from workbench.client import request

TRANSCRIPTS = Path('~/.claude/projects').expanduser()
APP_LOGS = Path('~/Library/Logs/Claude').expanduser()
APP_LOG_NAMES = ('main4.log', 'main3.log', 'main2.log', 'main1.log', 'main.log')
POST_TOOL = 'mcp__hearthbot__post_message'
QUESTION_TOOL = 'AskUserQuestion'
THREADS_METRIC = 'asks_raw_threads'
PROMPTS_METRIC = 'asks_raw_mac_prompts'
REPORT_DAYS = 14
REPEAT_WINDOW = timedelta(days=7)
LOG_TIME = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ')
KEVINS_WORDS = re.compile(r'<cited [^>]*author="user"|<message [^>]*trust="principal"')
PROMPT_SHOWN = re.compile(r'Emitted tool permission request ([0-9a-f-]{36}) for (\S+)')
PROMPT_ANSWERED = re.compile(r'(?:permission response for |respondToToolPermission: requestId=)([0-9a-f-]{36})')
PROMPT_WITHDRAWN = re.compile(r'Permission request ([0-9a-f-]{36}) for \S+ aborted')
SEEN_AFTER = timedelta(seconds=10)


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def calls_in_line(line: str) -> list[tuple[datetime, dict]]:
    if '"tool_use"' not in line or (POST_TOOL not in line and QUESTION_TOOL not in line):
        return []
    entry = json.loads(line)
    content = (entry.get('message') or {}).get('content')
    if not isinstance(content, list) or not entry.get('timestamp'):
        return []
    blocks = [block for block in content if isinstance(block, dict) and block.get('type') == 'tool_use']
    return [(parse_time(entry['timestamp']), block) for block in blocks]


def is_coordinator_alone(line: str) -> bool | None:
    if '"enqueue"' not in line or ('<relay from=' not in line and '<wake' not in line):
        return None
    entry = json.loads(line)
    content = entry.get('content')
    if entry.get('operation') != 'enqueue' or not isinstance(content, str):
        return None
    if KEVINS_WORDS.search(content):
        return False
    return True if '<relay from="coordinator"' in content else None


def calls_kevin_saw(path: Path) -> Iterator[tuple[datetime, dict]]:
    waiting: list[tuple[datetime, dict]] = []
    with path.open(errors='ignore') as lines:
        for line in lines:
            if not line.endswith('\n'):
                continue
            answered_by_coordinator = is_coordinator_alone(line)
            if answered_by_coordinator is not None:
                yield from (call for call in waiting if not answered_by_coordinator or call[1]['name'] == QUESTION_TOOL)
                waiting = []
            waiting.extend(calls_in_line(line))
    yield from waiting


def asks_of_call(block: dict) -> list[dict]:
    if block['name'] == POST_TOOL:
        ask = ask_in(block['input'].get('text', ''))
        return [ask] if ask else []
    if block['name'] == QUESTION_TOOL:
        return [{'category': 'decision', 'tickets': [], 'words': frozenset()} for _ in block['input']['questions']]
    return []


def thread_asks(root: Path, since: datetime) -> list[dict]:
    calls: dict[str, tuple[datetime, dict]] = {}
    for path in root.glob('*/*.jsonl'):
        if path.stat().st_mtime < since.timestamp():
            continue
        for at, block in calls_kevin_saw(path):
            if at >= since and (block['id'] not in calls or at < calls[block['id']][0]):
                calls[block['id']] = (at, block)
    found = [{'at': at, **ask} for at, block in calls.values() for ask in asks_of_call(block)]
    return without_repeats(sorted(found, key=lambda ask: ask['at']))


def without_repeats(asks: list[dict]) -> list[dict]:
    return [ask for index, ask in enumerate(asks) if not any(
        ask['at'] - other['at'] < REPEAT_WINDOW and is_same_ask(ask['words'], other['words'])
        for other in asks[:index])]


def log_lines(folder: Path) -> Iterator[tuple[datetime, str]]:
    for path in filter(Path.exists, (folder / name for name in APP_LOG_NAMES)):
        with path.open(errors='ignore') as lines:
            stamped = ((LOG_TIME.match(line), line) for line in lines)
            yield from ((datetime.fromisoformat(at[1]).astimezone(timezone.utc), line) for at, line in stamped if at)


def note_prompt(prompts: dict[str, dict], at: datetime, line: str) -> None:
    shown, answered, withdrawn = (
        pattern.search(line) for pattern in (PROMPT_SHOWN, PROMPT_ANSWERED, PROMPT_WITHDRAWN))
    if shown and shown[2] != QUESTION_TOOL:
        prompts[shown[1]] = {'at': at, 'clicked': False, 'withdrawn_at': None}
    elif answered and answered[1] in prompts:
        prompts[answered[1]]['clicked'] = True
    elif withdrawn and withdrawn[1] in prompts:
        prompts[withdrawn[1]]['withdrawn_at'] = at


def prompt_history(folder: Path) -> tuple[datetime, list[dict]]:
    first: datetime | None = None
    prompts: dict[str, dict] = {}
    for at, line in log_lines(folder):
        first = first or at
        note_prompt(prompts, at, line)
    if first is None:
        raise RuntimeError(f'no app log with a time in {folder}')
    return first, list(prompts.values())


def reached_kevin(prompt: dict) -> bool:
    withdrawn_at = prompt['withdrawn_at']
    return prompt['clicked'] or withdrawn_at is None or withdrawn_at - prompt['at'] >= SEEN_AFTER


def day_of(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime('%Y-%m-%d')


def days_between(first: datetime, now: datetime) -> list[str]:
    count = (now.date() - first.date()).days
    return [day_of(first + timedelta(days=offset)) for offset in range(1, count)]


def day_row(metric: str, day: str, asks: list[dict], extra: dict) -> dict:
    mine = [{'category': ask['category'], 'tickets': ask['tickets']} for ask in asks if day_of(ask['at']) == day]
    return {'metric': metric, 'day': day, 'value': len(mine), 'detail': {'asks': mine, **extra}}


def rows_to_post(now: datetime, transcripts: Path = TRANSCRIPTS, app_logs: Path = APP_LOGS) -> list[dict]:
    earliest = now - timedelta(days=REPORT_DAYS)
    threads = thread_asks(transcripts, earliest - REPEAT_WINDOW)
    rows = [day_row(THREADS_METRIC, day, threads, {}) for day in days_between(earliest, now)]
    first_logged, prompts = prompt_history(app_logs)
    asks = [{**prompt, 'category': 'permission', 'tickets': []} for prompt in prompts if reached_kevin(prompt)]
    for day in days_between(max(first_logged, earliest), now):
        not_clicked = sum(1 for ask in asks if day_of(ask['at']) == day and not ask['clicked'])
        rows.append(day_row(PROMPTS_METRIC, day, asks, {'not_clicked_on_the_mac': not_clicked}))
    return rows


def main() -> None:
    rows = rows_to_post(datetime.now(timezone.utc))
    if '--dry-run' in sys.argv:
        for row in rows:
            print(row['day'], row['metric'], row['value'])
        return
    print(json.dumps(request('POST', '/api/okr/history', {'rows': rows})))


if __name__ == '__main__':
    main()
