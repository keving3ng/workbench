import calendar
import sqlite3
from dataclasses import asdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from workbench.errors import require
from workbench.spend_prices import PRICES, PRICES_CHECKED_ON, PROMPT_BAND_FLOORS, SUBSCRIPTIONS, usd_for

TABLE = 'spend_usage'
ZONE_NAME = 'America/Toronto'
ZONE = ZoneInfo(ZONE_NAME)
MAX_ROWS = 2000
MODEL_LIMIT = 120
MAX_COUNT = 10 ** 13
MAX_PAID_USD = 1_000_000
DAY_PERIODS = 31
MONTH_PERIODS = 24
EARLIEST_DAY = '2026-01-01'
WEEK_PERIODS = 13
DAYS_PER_WEEK = 7
TOKEN_COLUMNS = (
    'input_tokens', 'output_tokens', 'cache_write_5m_tokens', 'cache_write_1h_tokens', 'cache_read_tokens',
)
COUNT_COLUMNS = (*TOKEN_COLUMNS, 'web_searches', 'requests')
KEY_COLUMNS = ('day', 'source', 'model', 'prompt_band', 'fast')
BULLPEN = 'bullpen'
SPEND_REPORTER = 'claude-mac'
MAC_SOURCES = {'mac_claude': 'Claude on your Mac', 'mac_codex': 'Codex on your Mac', 'openrouter': 'OpenRouter'}
SOURCE_LABELS = {BULLPEN: 'Bullpen on Jonas', **MAC_SOURCES}
PAID_SOURCE = 'openrouter'
SEVERAL_MODELS = 'several models'
UNKNOWN_MODEL = 'unknown model'
FULL_FROM = {'mac_claude': '2026-12-01'}
NOT_MEASURED = (
    'Claude cloud chats, including project chats and cloud threads, leave no log we can read.',
    'ChatGPT in the browser or app, and Codex anywhere but your Mac.',
    'Bullpen runs before its per-run records began, and its OpenRouter failover charges.',
    'Claude Code transcripts on the Mac older than 30 days are mostly deleted.',
    'Extra usage or other pay-as-you-go charges on your Anthropic or OpenAI accounts.',
)


def ensure_spend_table(db: sqlite3.Connection) -> None:
    counts = ', '.join(f'{column} INTEGER NOT NULL' for column in COUNT_COLUMNS)
    db.execute(f'''CREATE TABLE IF NOT EXISTS {TABLE} (
        day TEXT NOT NULL, source TEXT NOT NULL, model TEXT NOT NULL,
        prompt_band INTEGER NOT NULL, fast INTEGER NOT NULL, {counts},
        paid_usd REAL, reported_at REAL NOT NULL,
        PRIMARY KEY ({', '.join(KEY_COLUMNS)}))''')


def toronto_day(moment: float) -> str:
    return datetime.fromtimestamp(moment, ZONE).date().isoformat()


def valid_day(value: object, today: str) -> str:
    require(isinstance(value, str), 'day must be YYYY-MM-DD')
    try:
        parsed = date.fromisoformat(value).isoformat()
    except ValueError:
        parsed = None
    require(parsed == value, 'day must be YYYY-MM-DD')
    require(value <= today, 'day is in the future')
    require(value >= EARLIEST_DAY, f'day is before {EARLIEST_DAY}')
    return value


def valid_count(row: dict, column: str) -> int:
    value = row.get(column, 0)
    require(type(value) is int and 0 <= value < MAX_COUNT, f'{column} must be a whole number of zero or more')
    return value


def valid_paid(row: dict) -> float | None:
    value = row.get('paid_usd')
    if value is None:
        return None
    require(row.get('source') == PAID_SOURCE, f'paid_usd is only for {PAID_SOURCE}')
    require(type(value) in (int, float) and 0 <= value < MAX_PAID_USD, 'paid_usd must be a number of zero or more')
    return float(value)


def valid_band(row: dict) -> int:
    band = valid_count(row, 'prompt_band')
    require(band <= len(PROMPT_BAND_FLOORS), f'prompt_band must be from 0 to {len(PROMPT_BAND_FLOORS)}')
    return band


def valid_row(row: object, today: str) -> dict:
    require(isinstance(row, dict), 'each row must be an object')
    known = isinstance(row.get('source'), str) and row['source'] in MAC_SOURCES
    require(known, f'source must be one of {", ".join(MAC_SOURCES)}')
    model = row.get('model')
    require(isinstance(model, str) and 0 < len(model) <= MODEL_LIMIT, 'model is required')
    return {
        'day': valid_day(row.get('day'), today),
        'source': row['source'],
        'model': model,
        'prompt_band': valid_band(row),
        'fast': int(bool(row.get('fast'))),
        **{column: valid_count(row, column) for column in COUNT_COLUMNS},
        'paid_usd': valid_paid(row),
    }


def record_spend_rows(db: sqlite3.Connection, rows: object, now: float) -> int:
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_ROWS, f'rows must be a list of 1 to {MAX_ROWS} items')
    today = toronto_day(now)
    valid = [valid_row(row, today) for row in rows]
    columns = (*KEY_COLUMNS, *COUNT_COLUMNS, 'paid_usd', 'reported_at')
    kept = ', '.join(f'{column}=MAX({column}, excluded.{column})' for column in COUNT_COLUMNS)
    db.executemany(
        f'INSERT INTO {TABLE} ({", ".join(columns)}) VALUES ({", ".join(":" + name for name in columns)}) '
        f'ON CONFLICT({", ".join(KEY_COLUMNS)}) DO UPDATE SET {kept}, '
        'paid_usd=COALESCE(MAX(paid_usd, excluded.paid_usd), excluded.paid_usd, paid_usd), '
        'reported_at=excluded.reported_at',
        [{**row, 'reported_at': now} for row in valid],
    )
    return len(valid)


def mac_entries(db: sqlite3.Connection) -> list[dict]:
    entries = []
    for stored in db.execute(f'SELECT * FROM {TABLE}'):
        row = dict(stored)
        paid = row['source'] == PAID_SOURCE
        usd = None if paid else usd_for(row)
        entries.append({
            'day': row['day'], 'source': row['source'], 'model': row['model'], 'usd': usd,
            'paid_usd': row['paid_usd'] or 0.0, 'unpriced': int(not paid and usd is None),
            'tokens': {
                'input': row['input_tokens'], 'output': row['output_tokens'], 'cache_read': row['cache_read_tokens'],
                'cache_write': row['cache_write_5m_tokens'] + row['cache_write_1h_tokens'],
            },
        })
    return entries


def bullpen_model(stored: str | None) -> str:
    if not stored:
        return UNKNOWN_MODEL
    return SEVERAL_MODELS if ',' in stored else stored


def bullpen_entries(db: sqlite3.Connection) -> list[dict]:
    query = ('SELECT recorded_at, model, input_tokens, output_tokens, cache_read_input_tokens, '
             'cache_creation_input_tokens, estimated_cost_usd FROM usage_rows WHERE reporter=?')
    entries = []
    for row in db.execute(query, (BULLPEN,)):
        entries.append({
            'day': toronto_day(datetime.fromisoformat(row['recorded_at']).timestamp()),
            'source': BULLPEN, 'model': bullpen_model(row['model']), 'usd': row['estimated_cost_usd'],
            'paid_usd': 0.0, 'unpriced': int(row['estimated_cost_usd'] is None),
            'tokens': {
                'input': row['input_tokens'] or 0, 'output': row['output_tokens'] or 0,
                'cache_read': row['cache_read_input_tokens'] or 0,
                'cache_write': row['cache_creation_input_tokens'] or 0,
            },
        })
    return entries


def month_days(day: date) -> int:
    return calendar.monthrange(day.year, day.month)[1]


def subscription_costs(start: date, end: date) -> list[dict]:
    paid = []
    for plan in SUBSCRIPTIONS:
        first = max(start, date.fromisoformat(plan.first_day))
        last = min(end, date.fromisoformat(plan.last_day) if plan.last_day else end)
        days = (first + timedelta(days=offset) for offset in range((last - first).days + 1))
        usd = sum(plan.monthly_usd / month_days(day) for day in days)
        if usd:
            paid.append({'name': plan.name, 'usd': round(usd, 2)})
    return paid


def period_bounds(kind: str, today: date, first: date) -> list[tuple[date, date]]:
    if kind == 'day':
        starts = [today - timedelta(days=back) for back in range(DAY_PERIODS)]
        return [(start, start) for start in starts]
    if kind == 'week':
        monday = today - timedelta(days=today.weekday())
        starts = [monday - timedelta(days=DAYS_PER_WEEK * back) for back in range(WEEK_PERIODS)]
        return [(start, start + timedelta(days=DAYS_PER_WEEK - 1)) for start in starts]
    bounds, start = [], today.replace(day=1)
    while start >= first.replace(day=1) and len(bounds) < MONTH_PERIODS:
        bounds.append((start, start.replace(day=month_days(start))))
        start = (start - timedelta(days=1)).replace(day=1)
    return bounds


def gaps_for(start: date, end: date, today: date, inside: list[dict], sources: list[dict]) -> list[str]:
    gaps = []
    if end >= today:
        gaps.append('Still running: this period is not over.')
    for source in sources:
        if source['id'] == PAID_SOURCE:
            continue
        if source['full_from'] is None:
            gaps.append(f'{source["label"]}: nothing recorded yet.')
        elif start.isoformat() < source['full_from']:
            gaps.append(f'{source["label"]}: records are incomplete before {source["full_from"]}.')
        elif end < today and source['reported_through'] <= end.isoformat():
            gaps.append(f'{source["label"]}: not fully reported for this period yet.')
    unpriced = sum(entry['unpriced'] for entry in inside)
    if unpriced:
        gaps.append(f'{unpriced} records have no price and are left out.')
    if any(entry['source'] == PAID_SOURCE for entry in inside):
        gaps.append('OpenRouter use is not in the list price total; only what you paid for it is shown.')
    if all(entry['usd'] is None for entry in inside) and not unpriced:
        gaps.append('No priced use was recorded in this period.')
    return gaps


def money_by(inside: list[dict], field: str) -> dict:
    totals: dict[str, float] = {}
    for entry in inside:
        if entry['usd'] is not None:
            totals[entry[field]] = totals.get(entry[field], 0.0) + entry['usd']
    return {name: round(usd, 2) for name, usd in sorted(totals.items(), key=lambda item: -item[1])}


def token_totals(inside: list[dict]) -> dict:
    return {kind: sum(entry['tokens'][kind] for entry in inside)
            for kind in ('input', 'output', 'cache_write', 'cache_read')}


def period_row(start: date, end: date, today: date, entries: list[dict], sources: list[dict]) -> dict:
    inside = [entry for entry in entries if start.isoformat() <= entry['day'] <= end.isoformat()]
    gaps = gaps_for(start, end, today, inside, sources)
    paid = subscription_costs(start, min(end, today))
    openrouter = round(sum(entry['paid_usd'] for entry in inside), 2)
    if openrouter:
        paid.append({'name': 'OpenRouter', 'usd': openrouter})
    priced = [entry['usd'] for entry in inside if entry['usd'] is not None]
    return {
        'start': start.isoformat(), 'end': end.isoformat(), 'complete': not gaps, 'gaps': gaps,
        'equivalent_usd': round(sum(priced), 2) if priced else None,
        'by_source': money_by(inside, 'source'), 'by_model': money_by(inside, 'model'),
        'tokens': token_totals(inside), 'paid_usd': round(sum(item['usd'] for item in paid), 2), 'paid': paid,
    }


def source_row(source: str, entries: list[dict], reported: dict[str, str]) -> dict:
    days = [entry['day'] for entry in entries if entry['source'] == source]
    first = min(days, default=None)
    return {'id': source, 'label': SOURCE_LABELS[source], 'first_day': first, 'last_day': max(days, default=None),
            'full_from': FULL_FROM.get(source, first), 'reported_through': reported.get(source, '')}


def last_reports(db: sqlite3.Connection) -> dict[str, str]:
    mac = db.execute(f'SELECT MAX(reported_at) FROM {TABLE}').fetchone()[0]
    bullpen = db.execute('SELECT MAX(received_at) FROM usage_rows WHERE reporter=?', (BULLPEN,)).fetchone()[0]
    latest = {BULLPEN: bullpen, **dict.fromkeys(MAC_SOURCES, mac)}
    return {source: toronto_day(moment) for source, moment in latest.items() if moment is not None}


def loaded_usage(db: sqlite3.Connection) -> tuple[list[dict], list[dict]]:
    entries = [*bullpen_entries(db), *mac_entries(db)]
    reported = last_reports(db)
    return entries, [source_row(source, entries, reported) for source in SOURCE_LABELS]


def recent_periods(db: sqlite3.Connection, now: float, count: int) -> dict:
    entries, sources = loaded_usage(db)
    today = datetime.fromtimestamp(now, ZONE).date()
    return {
        kind: [period_row(start, end, today, entries, sources)
               for start, end in period_bounds(kind, today, today - timedelta(days=DAY_PERIODS * count))[:count]]
        for kind in ('day', 'week', 'month')
    }


def spend_report(db: sqlite3.Connection, now: float) -> dict:
    entries, sources = loaded_usage(db)
    today = datetime.fromtimestamp(now, ZONE).date()
    first = date.fromisoformat(min((entry['day'] for entry in entries), default=today.isoformat()))
    periods = {
        kind: [period_row(start, end, today, entries, sources) for start, end in period_bounds(kind, today, first)]
        for kind in ('day', 'week', 'month')
    }
    return {
        'timezone': ZONE_NAME, 'today': today.isoformat(), 'sources': sources, 'periods': periods,
        'not_measured': list(NOT_MEASURED),
        'subscriptions': [asdict(plan) for plan in SUBSCRIPTIONS],
        'prices': {'checked_on': PRICES_CHECKED_ON, 'usd_per_million_tokens': [asdict(price) for price in PRICES]},
        'rules': {
            'equivalent': 'What the same tokens would cost at API list price. Not a bill. Bullpen uses the cost '
                          'the Claude Agent SDK reported for each run; Mac usage is priced from the table here.',
            'paid': 'Subscriptions spread evenly over the days of each month, plus OpenRouter charges. Never added '
                    'to the equivalent figure. Plan prices and tiers, and start dates before 27 Dec, are '
                    'assumptions, not read from bills. Tell Claude if one is wrong.',
        },
    }
