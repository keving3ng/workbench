import sqlite3
import time

from workbench.errors import require

MCP_CALL_METRIC = 'mcp_call_success_pct'
OUTCOMES = ('ok', 'error', 'refused')
TOOL_NAME_LIMIT = 64


def ensure_mcp_calls_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS mcp_calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, tool TEXT NOT NULL,
        outcome TEXT NOT NULL, actor TEXT NOT NULL, recorded_at REAL NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS mcp_calls_day ON mcp_calls(day)')


def record_call(db: sqlite3.Connection, data: object, actor: str, now: float | None = None) -> dict:
    require(isinstance(data, dict), 'MCP call payload must be a JSON object')
    tool, outcome = data.get('tool'), data.get('outcome')
    require(isinstance(tool, str) and 0 < len(tool) <= TOOL_NAME_LIMIT,
            f'tool must name the MCP tool in 1 to {TOOL_NAME_LIMIT} characters')
    require(outcome in OUTCOMES, 'outcome must be one of ' + ', '.join(OUTCOMES))
    recorded_at = time.time() if now is None else now
    day = time.strftime('%Y-%m-%d', time.gmtime(recorded_at))
    db.execute('INSERT INTO mcp_calls(day,tool,outcome,actor,recorded_at) VALUES(?,?,?,?,?)',
               (day, tool, outcome, actor, recorded_at))
    return {'day': day, 'tool': tool, 'outcome': outcome}


def daily_success_rows(db: sqlite3.Connection, now: float) -> list[dict]:
    by_day: dict[str, dict] = {}
    for row in db.execute('SELECT day, outcome, count(*) AS calls FROM mcp_calls GROUP BY day, outcome'):
        by_day.setdefault(row['day'], dict.fromkeys(OUTCOMES, 0))[row['outcome']] = row['calls']
    rows = []
    for day, counts in sorted(by_day.items()):
        calls = sum(counts.values())
        rows.append({
            'metric': MCP_CALL_METRIC, 'sampled_at': f'{day}T00:00:00Z', 'day': day,
            'value': round(100 * counts['ok'] / calls, 1), 'detail': {**counts, 'calls': calls}, 'recorded_at': now,
        })
    return rows
