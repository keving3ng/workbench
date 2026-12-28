import json
import sqlite3
from datetime import date

from workbench.errors import require
from workbench.spend import MAX_COUNT, toronto_day, valid_day

TABLE = 'spend_tool_weeks'
KINDS = (
    'tests', 'waiting', 'scripts', 'git', 'search', 'build', 'advisor', 'docker', 'workbench', 'manta', 'other',
)
TIMES = ('median_s', 'p95_s', 'p99_s', 'blocked_hours')
MAX_WEEKS = 10
REPORT_WEEKS = 6


def ensure_tool_week_table(db: sqlite3.Connection) -> None:
    db.execute(f'''CREATE TABLE IF NOT EXISTS {TABLE} (
        week TEXT PRIMARY KEY, calls INTEGER NOT NULL, sleep_checked INTEGER NOT NULL, kinds TEXT NOT NULL)''')


def valid_calls(value: object) -> int:
    require(type(value) is int and 0 < value < MAX_COUNT, 'calls must be a whole number above zero')
    return value


def valid_kind(value: object) -> dict:
    require(isinstance(value, dict) and set(value) == {'calls', *TIMES}, f'a kind needs calls, {", ".join(TIMES)}')
    for name in TIMES:
        known = type(value[name]) in (int, float) and 0 <= value[name] < MAX_COUNT
        require(known, f'{name} must be a number of zero or more')
    return {'calls': valid_calls(value['calls']), **{name: float(value[name]) for name in TIMES}}


def valid_week(entry: object, today: str) -> tuple[str, int, int, str]:
    fields = {'week', 'calls', 'sleep_checked', 'kinds'}
    require(isinstance(entry, dict) and set(entry) == fields, 'a week has the wrong fields')
    week = valid_day(entry['week'], today)
    require(date.fromisoformat(week).weekday() == 0, 'week must be a Monday')
    require(type(entry['sleep_checked']) is bool, 'sleep_checked must be true or false')
    kinds = entry['kinds']
    require(isinstance(kinds, dict) and set(kinds) <= set(KINDS), 'kinds has an unknown key')
    stored = {kind: valid_kind(value) for kind, value in kinds.items()}
    return week, valid_calls(entry['calls']), int(entry['sleep_checked']), json.dumps(stored)


def record_tool_weeks(db: sqlite3.Connection, weeks: object, now: float) -> int:
    require(isinstance(weeks, list) and 0 < len(weeks) <= MAX_WEEKS, f'weeks must be a list of 1 to {MAX_WEEKS} items')
    today = toronto_day(now)
    valid = [valid_week(entry, today) for entry in weeks]
    db.executemany(
        f'INSERT INTO {TABLE} (week, calls, sleep_checked, kinds) VALUES (?, ?, ?, ?) '
        'ON CONFLICT(week) DO UPDATE SET '
        'calls=excluded.calls, sleep_checked=excluded.sleep_checked, kinds=excluded.kinds '
        'WHERE excluded.calls > calls OR (excluded.calls = calls AND excluded.sleep_checked >= sleep_checked)',
        valid,
    )
    return len(valid)


def tool_week_report(db: sqlite3.Connection) -> list[dict]:
    stored = db.execute(f'SELECT week, calls, sleep_checked, kinds FROM {TABLE} ORDER BY week DESC LIMIT ?',
                        (REPORT_WEEKS,))
    return [{'week': row['week'], 'calls': row['calls'], 'sleep_checked': bool(row['sleep_checked']),
             'kinds': json.loads(row['kinds'])} for row in stored]
