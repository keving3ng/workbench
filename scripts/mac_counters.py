import json
import re
import sys
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path

from workbench.spend import EARLIEST_DAY, TOKEN_COLUMNS, ZONE
from workbench.spend_counters import BAND_CEILINGS, BAND_LABELS, VERDICTS
from workbench.spend_prices import PROMPT_BAND_FLOORS, usd_for

WAIT_COMMAND = re.compile(r'\bsleep\s+\d|gh run watch|gh pr checks|until .*do|while .*(curl|gh )')
WAIT_TOOLS = ('TaskOutput', 'mcp__manta__job')
REVIEW_DESCRIPTION = re.compile(r'review|verify|audit|check', re.IGNORECASE)
REPORT_TOOL = re.compile(r'handback|hand_back|sendmessage|structured', re.IGNORECASE)
FAILED = re.compile(r"\b(not ready|do not (merge|ship)|changes? (required|requested|needed)|needs? (work|changes|fix)"
                    r"|blocking (finding|issue|bug)s?:|must[- ]fix|fails?\b|reject)", re.IGNORECASE)
PASSED = re.compile(r"\b(no blocking|nothing blocking|no must[- ]fix|approve[d]?\b|safe to (merge|ship)"
                    r"|pass(es|ed)?\b|ready to (merge|ship))", re.IGNORECASE)
PASSED_MARK = 'VERDICT_OK'
VERDICT_HEAD = 600
TICKET_ID = re.compile(r'\b[A-Z]{3,}-\d+\b')
ROLLING_DAYS = 7
MALFORMED = (AttributeError, TypeError, ValueError)


def is_wait(block: dict) -> bool:
    if block.get('type') != 'tool_use':
        return False
    command = (block.get('input') or {}).get('command') or ''
    return block.get('name') in WAIT_TOOLS or (block.get('name') == 'Bash' and bool(WAIT_COMMAND.search(command)))


def day_of(moment: datetime) -> str:
    return moment.astimezone(ZONE).date().isoformat()


def said_in(block: dict) -> str:
    if block.get('type') == 'tool_use' and REPORT_TOOL.search(block.get('name') or ''):
        return ' '.join(value for value in (block.get('input') or {}).values() if isinstance(value, str))
    return block.get('text') or ''


def verdict_of(text: str) -> str:
    head = PASSED.sub(f' {PASSED_MARK} ', text[:VERDICT_HEAD])
    if FAILED.search(head):
        return 'failed'
    return 'passed' if PASSED_MARK in head else 'unclear'


def skip(path: Path, part: str) -> None:
    print(f'skipped an unreadable {part} in {path}', file=sys.stderr)


def description_of(transcript: Path) -> str:
    meta = transcript.with_name(f'{transcript.stem}.meta.json')
    if not meta.exists():
        return ''
    try:
        description = json.loads(meta.read_text()).get('description') or ''
    except (OSError, *MALFORMED):
        skip(meta, 'file')
        return ''
    return description if isinstance(description, str) else ''


def said_by_assistant(line: str) -> tuple[str | None, str]:
    entry = json.loads(line)
    message = entry.get('message')
    if not isinstance(message, dict) or message.get('role') != 'assistant':
        return None, ''
    stamp = entry.get('timestamp')
    day = day_of(datetime.fromisoformat(stamp.replace('Z', '+00:00'))) if stamp else None
    content = message.get('content')
    said = [said_in(block) for block in content] if isinstance(content, list) else []
    return day, next((text for text in reversed(said) if text), '')


def final_report(transcript: Path) -> tuple[str | None, str]:
    day, text = None, ''
    with transcript.open(errors='replace') as lines:
        for line in lines:
            if not line.endswith('\n'):
                continue
            try:
                line_day, said = said_by_assistant(line)
            except MALFORMED:
                skip(transcript, 'line')
                continue
            day, text = day or line_day, said or text
    return day, text


def review_runs(root: Path) -> Iterator[tuple[str, str, set[str]]]:
    for transcript in root.glob('**/subagents/**/*.jsonl'):
        description = description_of(transcript)
        if not REVIEW_DESCRIPTION.search(description):
            continue
        day, text = final_report(transcript)
        if day is not None:
            yield day, verdict_of(text), set(TICKET_ID.findall(description))


def add_cost(costs: dict, key: str, usd: float) -> None:
    cost = costs.setdefault(key, {'calls': 0, 'usd': 0.0})
    cost['calls'] += 1
    cost['usd'] += usd


def prompt_tokens(call: dict) -> int:
    return sum(call[column] for column in TOKEN_COLUMNS if column != 'output_tokens')


def prompt_band(call: dict) -> int:
    return sum(prompt_tokens(call) > floor for floor in PROMPT_BAND_FLOORS)


def band_of(call: dict) -> str:
    return BAND_LABELS[bisect_right(BAND_CEILINGS, prompt_tokens(call))]


def count_call(counters: dict, call: dict) -> None:
    priced = usd_for({**call, 'day': day_of(call['at']), 'prompt_band': prompt_band(call)})
    usd = priced or 0.0
    counters['unpriced_calls'] += priced is None
    if call['kind'] == 'advisor':
        add_cost(counters['advisor'], 'sub' if call['sub'] else 'main', usd)
        return
    if call['sub']:
        add_cost(counters['subagent_models'], call['model'], usd)
    add_cost(counters['context_bands'], band_of(call), usd)
    counters['claude_calls'] += call['kind'] == 'message'
    counters['wait_calls'] += call['waits']


def empty_day(day: str) -> dict:
    return {'day': day, 'claude_calls': 0, 'wait_calls': 0, 'unpriced_calls': 0, 'advisor': {},
            'subagent_models': {}, 'context_bands': {}, 'reviews': dict.fromkeys(VERDICTS, 0),
            'tickets_reviewed_7d': 0, 'tickets_rereviewed_7d': 0}


def calendar_days(first: str, last: str) -> list[str]:
    start = date.fromisoformat(first)
    length = (date.fromisoformat(last) - start).days + 1
    return [(start + timedelta(days=offset)).isoformat() for offset in range(length)]


def rolling_rounds(day: str, runs: list[tuple[str, str, set[str]]]) -> Counter:
    since = (date.fromisoformat(day) - timedelta(days=ROLLING_DAYS - 1)).isoformat()
    return Counter(ticket for run_day, _, tickets in runs if since <= run_day <= day for ticket in tickets)


def daily_counters(calls: list[dict], root: Path, today: str) -> list[dict]:
    runs = list(review_runs(root))
    first = max(min(day_of(call['at']) for call in calls), EARLIEST_DAY)
    days = {day: empty_day(day) for day in calendar_days(first, today)}
    for call in calls:
        counters = days.get(day_of(call['at']))
        if counters is not None:
            count_call(counters, call)
    for day, verdict, _ in runs:
        if day in days:
            days[day]['reviews'][verdict] += 1
    for day, counters in days.items():
        rounds = rolling_rounds(day, runs)
        counters['tickets_reviewed_7d'] = len(rounds)
        counters['tickets_rereviewed_7d'] = sum(count > 1 for count in rounds.values())
    return list(days.values())
