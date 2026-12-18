"""BENCH-212 follow-up: daily history of platform OKR values, read by Boardroom.

Thin by design: the collector (a Workbench job on Jonas) posts rows, and Boardroom reads them.
One row per (day, metric); posting the same day again replaces that row.
"""
import json
import re
import sqlite3

from workbench.errors import require

DAY_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')
METRIC_LIMIT = 64
MAX_ROWS_PER_POST = 500


def ensure_okr_history_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS okr_history (
        day TEXT NOT NULL, metric TEXT NOT NULL, value REAL, detail TEXT NOT NULL DEFAULT '{}',
        recorded_at REAL NOT NULL, PRIMARY KEY(day, metric))''')


def validate_row(row: dict) -> tuple[str, str, float | None, str]:
    day = row.get('day')
    metric = row.get('metric')
    value = row.get('value')
    detail = row.get('detail', {})
    require(isinstance(day, str) and DAY_PATTERN.match(day) is not None, 'day must be YYYY-MM-DD', 400)
    require(isinstance(metric, str) and 0 < len(metric) <= METRIC_LIMIT, 'metric is required', 400)
    require(value is None or (isinstance(value, (int, float)) and not isinstance(value, bool)),
            'value must be a number or null', 400)
    require(isinstance(detail, dict), 'detail must be an object', 400)
    return day, metric, None if value is None else float(value), json.dumps(detail, sort_keys=True)


def upsert_rows(db: sqlite3.Connection, rows: list, recorded_at: float) -> int:
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_ROWS_PER_POST,
            f'rows must be a list of 1 to {MAX_ROWS_PER_POST} items', 400)
    for row in rows:
        require(isinstance(row, dict), 'each row must be an object', 400)
        day, metric, value, detail = validate_row(row)
        db.execute(
            'INSERT INTO okr_history(day,metric,value,detail,recorded_at) VALUES(?,?,?,?,?) '
            'ON CONFLICT(day,metric) DO UPDATE SET value=excluded.value, detail=excluded.detail, '
            'recorded_at=excluded.recorded_at',
            (day, metric, value, detail, recorded_at),
        )
    return len(rows)


def list_rows(db: sqlite3.Connection, metric: str | None) -> list[dict]:
    if metric is None:
        cursor = db.execute('SELECT day,metric,value,detail,recorded_at FROM okr_history ORDER BY day, metric')
    else:
        cursor = db.execute(
            'SELECT day,metric,value,detail,recorded_at FROM okr_history WHERE metric=? ORDER BY day', (metric,),
        )
    rows = [dict(row) for row in cursor]
    for row in rows:
        row['detail'] = json.loads(row['detail'])
    return rows
