import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime

from workbench.boardroom import insert_record
from workbench.errors import require
from workbench.spend import SOURCE_LABELS, ZONE, recent_periods, toronto_day

LOG = logging.getLogger(__name__)
CAP_KIND = 'usage_cap'
METRIC_FIELDS = {'list_price': 'equivalent_usd', 'paid': 'paid_usd'}
METRIC_LABELS = {'list_price': 'List-price equivalent use', 'paid': 'Money paid'}
PERIODS = ('day', 'week', 'month')
PERIODS_CHECKED = 2
ALL_SOURCES = 'all'
MAX_LIMIT_USD = 1_000_000
ASK_DAYS = 14
DAY_SECONDS = 86400
STANDING_ASK = '''
SELECT 1 FROM boardroom_records ask WHERE ask.kind='ask' AND ask.subject_key=? AND (ask.status='live' OR EXISTS(
  SELECT 1 FROM boardroom_records answer WHERE answer.kind='ask_resolution' AND answer.subject_key=ask.id || '@v1'))
'''


def validate_cap(data: dict) -> dict:
    metric, period, source = data.get('metric'), data.get('period'), data.get('source') or ALL_SOURCES
    require(metric in METRIC_FIELDS, f'metric must be one of {", ".join(METRIC_FIELDS)}')
    require(period in PERIODS, f'period must be one of {", ".join(PERIODS)}')
    require(source == ALL_SOURCES or source in SOURCE_LABELS,
            f'source must be {ALL_SOURCES} or one of {", ".join(SOURCE_LABELS)}')
    require(source == ALL_SOURCES or metric == 'list_price', 'a paid cap cannot be limited to one source')
    require('limit_usd' in data, 'limit_usd is required; null removes the cap')
    limit = data['limit_usd']
    require(limit is None or (type(limit) in (int, float) and 0 < limit < MAX_LIMIT_USD),
            'limit_usd must be a number above zero, or null to remove the cap')
    return {'metric': metric, 'period': period, 'source': source, 'limit_usd': limit}


def live_caps(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute("SELECT * FROM boardroom_records WHERE kind=? AND status='live' ORDER BY subject_key",
                      (CAP_KIND,))
    return [{**json.loads(row['body']), 'id': row['id'], 'key': row['subject_key'], 'set_by': row['created_by'],
             'set_at': row['created_at']} for row in rows]


def period_figure(cap: dict, period: dict) -> float | None:
    if cap['source'] == ALL_SOURCES:
        return period[METRIC_FIELDS[cap['metric']]]
    return period['by_source'].get(cap['source'])


def ask_body(cap: dict, period: dict, value: float, now: float) -> dict:
    scope = 'all sources' if cap['source'] == ALL_SOURCES else SOURCE_LABELS[cap['source']]
    measured = ', '.join(SOURCE_LABELS[source] for source in period['by_source']) or 'no priced source'
    gaps = ' '.join(period['gaps'])
    return {
        'what': f'{METRIC_LABELS[cap["metric"]]} passed the {cap["period"]} cap of ${cap["limit_usd"]:,.2f} '
                f'for {scope}',
        'why': f'${value:,.2f} from {period["start"]} to {period["end"]}. Priced use comes from: {measured}. {gaps}'
               .strip(),
        'default_action': 'Nothing is stopped. Work carries on until you decide otherwise.',
        'deadline': now + ASK_DAYS * DAY_SECONDS,
        'version': 1,
    }


def evaluate_caps(db: sqlite3.Connection, now: float) -> None:
    caps = live_caps(db)
    if not caps:
        return
    periods = recent_periods(db, now, PERIODS_CHECKED)
    for cap in caps:
        for period in periods[cap['period']]:
            value = period_figure(cap, period)
            if period['end'] < cap['set_day'] or value is None or value <= cap['limit_usd']:
                continue
            breach = f'{CAP_KIND}:{cap["key"]}:{period["start"]}:{cap["limit_usd"]}'
            if db.execute(STANDING_ASK, (breach,)).fetchone():
                continue
            insert_record(db, 'ask', breach, ask_body(cap, period, value, now), 'workbench')


def evaluate_caps_safely(transaction: Callable[[], AbstractContextManager[sqlite3.Connection]], now: float) -> None:
    try:
        with transaction() as db:
            evaluate_caps(db, now)
    except (ArithmeticError, LookupError, TypeError, ValueError, sqlite3.Error):
        LOG.exception('Usage caps were not checked; the usage itself is saved')


def set_cap(db: sqlite3.Connection, data: dict, actor: str, now: float) -> None:
    cap = validate_cap(data)
    key = f'{cap["metric"]}:{cap["period"]}:{cap["source"]}'
    db.execute("UPDATE boardroom_records SET status='superseded' WHERE kind=? AND subject_key=? AND status='live'",
               (CAP_KIND, key))
    db.execute("UPDATE boardroom_records SET status='superseded' WHERE kind='ask' AND subject_key GLOB ? "
               "AND status='live'", (f'{CAP_KIND}:{key}:*',))
    if cap['limit_usd'] is not None:
        insert_record(db, CAP_KIND, key, {**cap, 'set_day': toronto_day(now)}, actor)
    evaluate_caps(db, now)


def cap_report(db: sqlite3.Connection, now: float) -> dict:
    caps = live_caps(db)
    if not caps:
        return {'status': 'not set', 'caps': []}
    periods = recent_periods(db, now, 1)
    today = datetime.fromtimestamp(now, ZONE).date().isoformat()
    for cap in caps:
        current = periods[cap['period']][0]
        cap.update(period_start=current['start'], current_usd=period_figure(cap, current), gaps=current['gaps'],
                   as_of=today)
    return {'status': 'set', 'caps': caps}
