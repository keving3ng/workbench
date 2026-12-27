import math
import sqlite3
import time
from statistics import median

from workbench.errors import require

MCP_CALL_METRIC = 'mcp_call_success_pct'
READ_MEDIAN_METRIC = 'task_read_tokens_median'
READ_P90_METRIC = 'task_read_tokens_p90'
MCP_METRICS = (MCP_CALL_METRIC, READ_MEDIAN_METRIC, READ_P90_METRIC)
OUTCOMES = ('ok', 'error', 'refused')
TOOL_NAME_LIMIT = 64
CHARS_LIMIT = 100_000_000
CHARS_PER_TOKEN = 4
P90 = 0.9


def ensure_mcp_calls_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS mcp_calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, tool TEXT NOT NULL,
        outcome TEXT NOT NULL, actor TEXT NOT NULL, recorded_at REAL NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS mcp_calls_day ON mcp_calls(day)')
    if 'read_chars' not in {row[1] for row in db.execute('PRAGMA table_info(mcp_calls)')}:
        db.execute('ALTER TABLE mcp_calls ADD COLUMN read_chars INTEGER')


def record_call(db: sqlite3.Connection, data: object, actor: str, now: float | None = None) -> dict:
    require(isinstance(data, dict), 'MCP call payload must be a JSON object')
    tool, outcome, chars = data.get('tool'), data.get('outcome'), data.get('read_chars')
    require(isinstance(tool, str) and 0 < len(tool) <= TOOL_NAME_LIMIT,
            f'tool must name the MCP tool in 1 to {TOOL_NAME_LIMIT} characters')
    require(outcome in OUTCOMES, 'outcome must be one of ' + ', '.join(OUTCOMES))
    require(chars is None or (type(chars) is int and 0 <= chars <= CHARS_LIMIT), 'read_chars must be a size')
    recorded_at = time.time() if now is None else now
    day = time.strftime('%Y-%m-%d', time.gmtime(recorded_at))
    db.execute('INSERT INTO mcp_calls(day,tool,outcome,actor,recorded_at,read_chars) VALUES(?,?,?,?,?,?)',
               (day, tool, outcome, actor, recorded_at, chars))
    return {'day': day, 'tool': tool, 'outcome': outcome}


def metric_row(metric: str, day: str, value: float, detail: dict) -> dict:
    return {'metric': metric, 'sampled_at': f'{day}T00:00:00Z', 'day': day, 'value': value, 'detail': detail}


def success_rows(db: sqlite3.Connection) -> list[dict]:
    by_day: dict[str, dict] = {}
    for row in db.execute('SELECT day, outcome, count(*) AS calls FROM mcp_calls GROUP BY day, outcome'):
        by_day.setdefault(row['day'], dict.fromkeys(OUTCOMES, 0))[row['outcome']] = row['calls']
    rows = []
    for day, counts in sorted(by_day.items()):
        calls = sum(counts.values())
        value = round(100 * counts['ok'] / calls, 1)
        rows.append(metric_row(MCP_CALL_METRIC, day, value, {**counts, 'calls': calls}))
    return rows


def read_size_rows(db: sqlite3.Connection) -> list[dict]:
    by_day: dict[str, list[int]] = {}
    for row in db.execute('SELECT day, read_chars FROM mcp_calls WHERE read_chars IS NOT NULL ORDER BY read_chars'):
        by_day.setdefault(row['day'], []).append(row['read_chars'] // CHARS_PER_TOKEN)
    rows = []
    for day, tokens in sorted(by_day.items()):
        detail = {'reads': len(tokens)}
        rows.append(metric_row(READ_MEDIAN_METRIC, day, round(median(tokens)), detail))
        rows.append(metric_row(READ_P90_METRIC, day, tokens[math.ceil(P90 * len(tokens)) - 1], detail))
    return rows


def daily_rows(db: sqlite3.Connection, now: float) -> list[dict]:
    return [{**row, 'recorded_at': now} for row in success_rows(db) + read_size_rows(db)]
