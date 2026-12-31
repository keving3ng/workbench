import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from workbench.ask_rows import is_storable
from workbench.errors import Problem, require

DAY_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')
FUTURE_ALLOWANCE = timedelta(minutes=5)
METRIC_LIMIT = 64
MAX_ROWS_PER_POST = 500


def ensure_okr_history_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS okr_samples (
        metric TEXT NOT NULL, sampled_at TEXT NOT NULL, day TEXT NOT NULL, value REAL,
        detail TEXT NOT NULL DEFAULT '{}', recorded_at REAL NOT NULL, PRIMARY KEY(metric, sampled_at))''')
    db.execute('CREATE INDEX IF NOT EXISTS okr_samples_day ON okr_samples(day)')
    legacy = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='okr_history'").fetchone()
    if legacy is not None:
        db.execute('''INSERT OR IGNORE INTO okr_samples(metric,sampled_at,day,value,detail,recorded_at)
            SELECT metric, day || 'T00:00:00Z', day, value, detail, recorded_at FROM okr_history''')


def parse_utc(text: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise Problem(400, 'sampled_at must be an ISO 8601 timestamp', 'invalid_sampled_at') from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def sample_time_for(row: dict) -> tuple[str, str]:
    sampled_at = row.get('sampled_at')
    day = row.get('day')
    if sampled_at is None:
        require(isinstance(day, str) and DAY_PATTERN.match(day) is not None, 'day must be YYYY-MM-DD', 400)
        parsed = parse_utc(f'{day}T00:00:00+00:00')
    else:
        require(isinstance(sampled_at, str), 'sampled_at must be an ISO 8601 timestamp', 400)
        parsed = parse_utc(sampled_at)
    require(parsed <= datetime.now(timezone.utc) + FUTURE_ALLOWANCE, 'sampled_at is in the future', 400)
    canonical = parsed.strftime('%Y-%m-%dT%H:%M:%SZ')
    return canonical, canonical[:10]


def validate_row(row: dict) -> tuple[str, str, str, float | None, str]:
    sampled_at, day = sample_time_for(row)
    metric = row.get('metric')
    value = row.get('value')
    detail = row.get('detail', {})
    require(isinstance(metric, str) and 0 < len(metric) <= METRIC_LIMIT, 'metric is required', 400)
    require(value is None or (isinstance(value, (int, float)) and not isinstance(value, bool)),
            'value must be a number or null', 400)
    require(isinstance(detail, dict), 'detail must be an object', 400)
    require(is_storable(metric, value, detail),
            'an asks_raw_ row needs detail.asks with one {category, tickets} per ask and a value that matches', 400)
    return metric, sampled_at, day, None if value is None else float(value), json.dumps(detail, sort_keys=True)


def kept_saved_value(db: sqlite3.Connection, metric: str, sampled_at: str, unreadable_repos: object) -> bool:
    saved = db.execute('SELECT detail FROM okr_samples WHERE metric=? AND sampled_at=? AND value IS NOT NULL',
                       (metric, sampled_at)).fetchone()
    if saved is None:
        return False
    detail = {**json.loads(saved['detail']), 'unreadable_repos': unreadable_repos}
    db.execute('UPDATE okr_samples SET detail=? WHERE metric=? AND sampled_at=?',
               (json.dumps(detail, sort_keys=True), metric, sampled_at))
    return True


def upsert_rows(db: sqlite3.Connection, rows: list, recorded_at: float) -> int:
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_ROWS_PER_POST,
            f'rows must be a list of 1 to {MAX_ROWS_PER_POST} items', 400)
    for row in rows:
        require(isinstance(row, dict), 'each row must be an object', 400)
        metric, sampled_at, day, value, detail = validate_row(row)
        unreadable_repos = row.get('detail', {}).get('unreadable_repos')
        if value is None and unreadable_repos and kept_saved_value(db, metric, sampled_at, unreadable_repos):
            continue
        db.execute(
            'INSERT INTO okr_samples(metric,sampled_at,day,value,detail,recorded_at) VALUES(?,?,?,?,?,?) '
            'ON CONFLICT(metric,sampled_at) DO UPDATE SET value=excluded.value, detail=excluded.detail, '
            'recorded_at=excluded.recorded_at',
            (metric, sampled_at, day, value, detail, recorded_at),
        )
    return len(rows)


def list_rows(db: sqlite3.Connection, metric: str | None) -> list[dict]:
    columns = 'metric, sampled_at, day, value, detail, recorded_at FROM okr_samples'
    if metric is None:
        cursor = db.execute(f'SELECT {columns} ORDER BY metric, sampled_at')
    else:
        cursor = db.execute(f'SELECT {columns} WHERE metric=? ORDER BY sampled_at', (metric,))
    rows = [dict(row) for row in cursor]
    for row in rows:
        row['detail'] = json.loads(row['detail'])
    return rows
