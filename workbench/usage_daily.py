import json
import sqlite3
from datetime import datetime, time, timedelta

from workbench.spend import BULLPEN, SPEND_REPORTER, ZONE, ZONE_NAME, toronto_day
from workbench.usage_rows import TABLE, TOKEN_FIELDS, UNATTRIBUTED, days_param

SUMMED = (*TOKEN_FIELDS, 'estimated_cost_usd')
COST_DECIMALS = 6
UNKNOWN_MODEL = 'unknown model'
UNSPLIT_GAP = 'Some rows ran several models without a per-model split.'
EXPECTED_REPORTERS = {
    BULLPEN: 'Bullpen runs on Jonas',
    SPEND_REPORTER: 'Claude Code sessions on the Mac',
}
NEVER_INCLUDED = (
    'Codex and OpenRouter use on the Mac is not split by ticket.',
    'Claude cloud chats leave no log we can read.',
)


def since_moment(now: float, days: int) -> str:
    first = datetime.fromtimestamp(now, ZONE).date() - timedelta(days=days - 1)
    return datetime.combine(first, time(), ZONE).isoformat()


def add_known(totals: dict, values: dict, fields: tuple) -> None:
    for field in fields:
        value = values.get(field)
        totals.setdefault(field, None)
        totals.setdefault(f'{field}_unknown', 0)
        if value is None:
            totals[f'{field}_unknown'] += 1
        else:
            totals[field] = (totals[field] or 0) + value


def model_counts(row: dict) -> tuple[dict, bool]:
    if row['model_usage']:
        return json.loads(row['model_usage']), False
    model = row['model'] or UNKNOWN_MODEL
    return {model: {field: row[field] for field in TOKEN_FIELDS}}, ',' in model


def add_row(entry: dict, row: dict) -> None:
    entry['rows'] += 1
    add_known(entry, row, SUMMED)
    split, unsplit = model_counts(row)
    for model, counts in split.items():
        add_known(entry['models'].setdefault(model, {}), counts, TOKEN_FIELDS)
    if unsplit and UNSPLIT_GAP not in entry['gaps']:
        entry['gaps'].append(UNSPLIT_GAP)


def finish(entry: dict) -> dict:
    missing = [field for field in SUMMED if entry[f'{field}_unknown']]
    if missing:
        entry['gaps'].append(f'Not reported by every row: {", ".join(missing)}.')
    if entry['estimated_cost_usd'] is not None:
        entry['estimated_cost_usd'] = round(entry['estimated_cost_usd'], COST_DECIMALS)
    return entry


def stored_rows(db: sqlite3.Connection, reporter: str | None, since: str) -> list[dict]:
    query = f'SELECT * FROM {TABLE} WHERE julianday(recorded_at) >= julianday(?)'
    params = [since]
    if reporter is not None:
        query += ' AND reporter = ?'
        params.append(reporter)
    return [dict(row) for row in db.execute(query, params)]


def coverage(present: set, reporter: str | None) -> dict:
    visible = EXPECTED_REPORTERS if reporter is None else {reporter: EXPECTED_REPORTERS.get(reporter, reporter)}
    gaps = [f'{label}: no usage rows in this window.' for name, label in visible.items() if name not in present]
    if reporter is not None:
        gaps.append(f'Only rows reported by {reporter} are shown; other sources are hidden from this token.')
    label = None
    if present == {SPEND_REPORTER}:
        label = 'Mac only'
    elif present == {BULLPEN}:
        label = 'Bullpen only'
    return {'label': label, 'gaps': [*gaps, *NEVER_INCLUDED]}


def daily_usage_report(db: sqlite3.Connection, reporter: str | None, query: dict, now: float) -> dict:
    since = since_moment(now, days_param(query))
    rows = stored_rows(db, reporter, since)
    entries: dict[tuple, dict] = {}
    for row in rows:
        day = toronto_day(datetime.fromisoformat(row['recorded_at']).timestamp())
        key = (day, row['task_id'] or UNATTRIBUTED, row['reporter'], row['source'])
        entry = entries.setdefault(key, {
            'day': key[0], 'ticket': key[1], 'reporter': key[2], 'source': key[3],
            'rows': 0, 'models': {}, 'gaps': [],
        })
        add_row(entry, row)
    return {
        'timezone': ZONE_NAME, 'since': since, 'estimate': True,
        'coverage': coverage({row['reporter'] for row in rows}, reporter),
        'items': [finish(entries[key]) for key in sorted(entries)],
    }
