import json
import sqlite3
from datetime import datetime, timedelta

from workbench.errors import require
from workbench.spend import MAX_COUNT, MAX_ROWS, MODEL_LIMIT, toronto_day, valid_day

TABLE = 'spend_counters'
BAND_CEILINGS = (50_000, 100_000, 200_000, 400_000)
BAND_LABELS = ('<50k', '50-100k', '100-200k', '200-400k', '400k+')
ROLES = ('main', 'sub')
VERDICTS = ('passed', 'failed', 'unclear')
TOTALS = ('claude_calls', 'wait_calls', 'unpriced_calls', 'tickets_reviewed_7d', 'tickets_rereviewed_7d')
GROUPS = ('advisor', 'subagent_models', 'context_bands', 'reviews')
MODEL_GROUPS = 40
REPORT_DAYS = 31


def ensure_counter_table(db: sqlite3.Connection) -> None:
    db.execute(f'''CREATE TABLE IF NOT EXISTS {TABLE} (
        day TEXT PRIMARY KEY, weight INTEGER NOT NULL, counters TEXT NOT NULL, reported_at REAL NOT NULL)''')


def valid_total(value: object, name: str) -> int:
    require(type(value) is int and 0 <= value < MAX_COUNT, f'{name} must be a whole number of zero or more')
    return value


def valid_cost(value: object, name: str) -> dict:
    require(isinstance(value, dict) and set(value) == {'calls', 'usd'}, f'{name} must have calls and usd')
    usd = value['usd']
    require(type(usd) in (int, float) and 0 <= usd < MAX_COUNT, f'{name} usd must be a number of zero or more')
    return {'calls': valid_total(value['calls'], name), 'usd': float(usd)}


def valid_costs(value: object, name: str, allowed: tuple[str, ...] | None) -> dict:
    require(isinstance(value, dict) and len(value) <= MODEL_GROUPS, f'{name} must be a small object')
    for key in value:
        known = 0 < len(key) <= MODEL_LIMIT if allowed is None else key in allowed
        require(known, f'{name} has an unknown key')
    return {key: valid_cost(cost, name) for key, cost in value.items()}


def valid_verdicts(value: object) -> dict:
    require(isinstance(value, dict) and set(value) == set(VERDICTS), f'reviews must have {", ".join(VERDICTS)}')
    return {verdict: valid_total(value[verdict], 'reviews') for verdict in VERDICTS}


def valid_day_counters(entry: object, today: str) -> tuple[str, dict]:
    require(isinstance(entry, dict) and set(entry) == {'day', *TOTALS, *GROUPS}, 'counters have the wrong fields')
    return valid_day(entry['day'], today), {
        **{name: valid_total(entry[name], name) for name in TOTALS},
        'advisor': valid_costs(entry['advisor'], 'advisor', ROLES),
        'subagent_models': valid_costs(entry['subagent_models'], 'subagent_models', None),
        'context_bands': valid_costs(entry['context_bands'], 'context_bands', BAND_LABELS),
        'reviews': valid_verdicts(entry['reviews']),
    }


def record_counters(db: sqlite3.Connection, days: object, now: float) -> None:
    require(isinstance(days, list) and len(days) <= MAX_ROWS, f'counters must be a list of up to {MAX_ROWS} days')
    today = toronto_day(now)
    valid = [valid_day_counters(entry, today) for entry in days]
    db.executemany(
        f'INSERT INTO {TABLE} (day, weight, counters, reported_at) VALUES (?, ?, ?, ?) '
        'ON CONFLICT(day) DO UPDATE SET '
        'counters=CASE WHEN excluded.weight >= weight THEN excluded.counters ELSE counters END, '
        'weight=MAX(weight, excluded.weight), reported_at=excluded.reported_at',
        [(day, counters['claude_calls'] + sum(counters['reviews'].values()), json.dumps(counters), now)
         for day, counters in valid],
    )


def counter_report(db: sqlite3.Connection, now: float) -> dict:
    first, latest = db.execute(f'SELECT MIN(day), MAX(reported_at) FROM {TABLE}').fetchone()
    since = (datetime.fromisoformat(toronto_day(now)) - timedelta(days=REPORT_DAYS - 1)).date().isoformat()
    stored = db.execute(f'SELECT day, counters FROM {TABLE} WHERE day >= ? ORDER BY day', (since,))
    return {
        'first_day': first,
        'reported_through': None if latest is None else toronto_day(latest),
        'days': [{'day': row['day'], **json.loads(row['counters'])} for row in stored],
    }
