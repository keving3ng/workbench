import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from scripts.mac_spend import CLAUDE_TRANSCRIPTS
from scripts.mac_tool_calls import Row, read_logs, rows_of
from workbench.client import request
from workbench.spend import ZONE

SLEEP_LOG = Path('~/Library/Application Support/workbench-tool-times/sleep.json').expanduser()
SLEEP_LINE = re.compile(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}) (.*?)(?:\s{2}|\t|$)')
PMSET_SECONDS = 300
KEEP_SLEEP_SECONDS = 40 * 24 * 3600
HOUR = 3600
DAYS_PER_WEEK = 7
WEEKS_SENT = 2
MEDIAN = 0.5
P95 = 0.95
P99 = 0.99


def power_log() -> str:
    return subprocess.run(['pmset', '-g', 'log'], capture_output=True, text=True, errors='replace', check=True,
                          timeout=PMSET_SECONDS).stdout


def read_power_log(text: str) -> tuple[float, float, list[tuple[float, float]]]:
    first, last, asleep, spans = None, None, None, []
    for line in text.splitlines():
        found = SLEEP_LINE.match(line)
        if not found:
            continue
        last = datetime.strptime(found.group(1), '%Y-%m-%d %H:%M:%S %z').timestamp()
        first = last if first is None else first
        if found.group(2) == 'Sleep':
            asleep = asleep or last
        elif found.group(2) in ('Wake', 'DarkWake') and asleep:
            spans.append((asleep, last))
            asleep = None
    if first is None:
        raise RuntimeError('tool times not sent: the Mac sleep log is empty')
    return first, last, spans


def merged(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    joined: list[tuple[float, float]] = []
    for begin, end in sorted(spans):
        if joined and begin <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((begin, end))
    return joined


def remembered_sleep(text: str, path: Path) -> tuple[float, list[tuple[float, float]]]:
    since, until, spans = read_power_log(text)
    if path.exists():
        kept = json.loads(path.read_text())
        if since <= kept['until']:
            since = min(since, kept['since'])
        spans = [*spans, *((begin, end) for begin, end in kept['spans'] if end > until - KEEP_SLEEP_SECONDS)]
    spans = merged(spans)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix('.tmp')
    scratch.write_text(json.dumps({'since': since, 'until': until, 'spans': spans}))
    scratch.replace(path)
    return since, spans


def slept(spans: list[tuple[float, float]], begin: float, end: float) -> float:
    return sum(max(0.0, min(wake, end) - max(sleep, begin)) for sleep, wake in spans)


def lock_waits(rows: list[Row]) -> dict[int, float]:
    held: dict[str, list] = {}
    for row in rows:
        if row.lock:
            end = row.background_end if row.background_end is not None else row.end
            held.setdefault(row.lock, []).append((end, row.begin, row))
    waits = {}
    for items in held.values():
        free = 0.0
        for end, begin, row in sorted(items, key=lambda item: item[:2]):
            if not row.background:
                waits[id(row)] = max(0.0, min(end, free) - begin)
            free = max(free, end)
    return waits


def quantile(ordered: list[float], share: float) -> float:
    spot = share * (len(ordered) - 1)
    low = int(spot)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (spot - low)


def blocked_seconds(spans: list[tuple[tuple, float, float]]) -> float:
    total, edges = 0.0, {}
    for agent, begin, end in sorted(spans, key=lambda span: span[1:]):
        edge = edges.get(agent, 0.0)
        total += max(0.0, end - max(begin, edge))
        edges[agent] = max(edge, end)
    return total


def summary(spans: list[tuple[tuple, float, float, float]]) -> dict:
    lengths = sorted(length for _, _, _, length in spans)
    return {
        'calls': len(lengths), 'median_s': quantile(lengths, MEDIAN), 'p95_s': quantile(lengths, P95),
        'p99_s': quantile(lengths, P99),
        'blocked_hours': blocked_seconds([span[:3] for span in spans]) / HOUR,
    }


def day_start(day: date) -> float:
    return datetime(day.year, day.month, day.day, tzinfo=ZONE).timestamp()


def week_figures(rows: list[Row], waits: dict[int, float], sleeps: list, monday: date) -> dict | None:
    start, end = day_start(monday), day_start(monday + timedelta(days=DAYS_PER_WEEK))
    kinds: dict[str, list] = {}
    for row in rows:
        if not row.kind or not start <= row.at < end:
            continue
        begin = row.begin + (0.0 if row.kind == 'waiting' else waits.get(id(row), 0.0))
        asleep = slept(sleeps, begin, row.end)
        length = max(0.0, row.end - begin - asleep)
        kinds.setdefault(row.kind, []).append((row.agent, begin, row.end - asleep, length))
    calls = sum(len(spans) for spans in kinds.values())
    if not calls:
        return None
    return {'week': monday.isoformat(), 'calls': calls,
            'kinds': {kind: summary(spans) for kind, spans in kinds.items()}}


def complete_weeks(rows: list[Row], sleep_since: float, sleeps: list, today: date) -> list[dict]:
    this_monday = today - timedelta(days=today.weekday())
    oldest = min((row.at for row in rows), default=float('inf'))
    waits = lock_waits(rows)
    weeks = []
    for back in range(WEEKS_SENT, 0, -1):
        monday = this_monday - timedelta(days=DAYS_PER_WEEK * back)
        covered = oldest < day_start(monday)
        figures = week_figures(rows, waits, sleeps, monday) if covered else None
        if figures:
            weeks.append({**figures, 'sleep_checked': sleep_since <= day_start(monday)})
    return weeks


def tool_weeks(root: Path, sleep_text: str, state: Path, today: date) -> list[dict]:
    sleep_since, sleeps = remembered_sleep(sleep_text, state)
    return complete_weeks(rows_of(read_logs(root)), sleep_since, sleeps, today)


def main() -> None:
    weeks = tool_weeks(CLAUDE_TRANSCRIPTS, power_log(), SLEEP_LOG, datetime.now(ZONE).date())
    if not weeks:
        sys.exit('tool times not sent: the session logs do not cover a whole week')
    if '--dry-run' in sys.argv:
        print(json.dumps(weeks))
        return
    print(json.dumps(request('POST', '/api/okr/tool-times', {'weeks': weeks})))


if __name__ == '__main__':
    main()
