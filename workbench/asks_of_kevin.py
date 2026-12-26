import sqlite3
from calendar import timegm
from collections import Counter
from datetime import date

from workbench.ask_rows import CATEGORIES, asks_of_row
from workbench.idea_to_live import DAY_SECONDS, day_label
from workbench.okr_history import list_rows
from workbench.ticket_asks import ticket_asks

REPORT_DAYS = 30
SAME_ASK_SECONDS = 3 * DAY_SECONDS
TICKETS = 'tickets'
POSTED_SOURCES = {
    'leon': 'asks_raw_leon',
    'bullpen': 'asks_raw_bullpen',
    'keg_stamper': 'asks_raw_keg_stamper',
    'threads': 'asks_raw_threads',
    'mac_prompts': 'asks_raw_mac_prompts',
}
SOURCES = (*POSTED_SOURCES, TICKETS)
NOT_MEASURED = {
    'project_chat': 'The coordinator writes there, and Workbench has no way to read it yet',
}
RULE = (
    'An ask is one thing the system wants from Kevin: a question, an approval, a step by hand, a permission prompt '
    'or a ticket to close. It counts on the UTC day it first reached Kevin. The same ask again within seven days of'
    ' the last time counts once. When two sources ask about the same ticket within three days, only the first in '
    'this order counts it: Leon, Bullpen, Keg Stamper, threads, tickets. The total is the sum of the sources and '
    'has a value only on days when every measured source has one. Thread asks are found by wording, so they are an '
    'estimate, and one that the coordinator answered itself never reached Kevin and does not count. '
    'Ticket starts tapped in Keg Stamper count from the day Bullpen began to record who approved them, '
    'and its other approvals are not counted yet. A finished, live ticket sent to review is one to close. Any other '
    'ticket sent to review is an approval unless its reason was recorded, which began on 26 December 2026. '
    'A permission prompt counts when Kevin clicked it in the Mac app or '
    'when it stayed open for ten seconds or more.'
)


def day_start(day: str) -> float:
    return float(timegm(date.fromisoformat(day).timetuple()))


def asks_of_whole_day(row: dict) -> list[dict] | None:
    is_partial = row['recorded_at'] < day_start(row['day']) + DAY_SECONDS
    return None if is_partial else asks_of_row(row['value'], row['detail'])


def posted_asks(db: sqlite3.Connection, metric: str, days: list[str]) -> dict[str, list[dict] | None]:
    return {row['day']: asks_of_whole_day(row) for row in list_rows(db, metric) if row['day'] in days}


def is_asked_already(ask: dict, day: str, asked: dict[str, list[float]]) -> bool:
    at = day_start(day)
    return bool(ask['tickets']) and all(
        any(abs(at - other) <= SAME_ASK_SECONDS for other in asked.get(ticket, [])) for ticket in ask['tickets'])


def without_shared_asks(found: dict[str, dict[str, list[dict] | None]]) -> dict[str, dict[str, list[dict] | None]]:
    asked: dict[str, list[float]] = {}
    kept: dict[str, dict[str, list[dict] | None]] = {}
    for source in SOURCES:
        kept[source] = {
            day: None if asks is None else [ask for ask in asks if not is_asked_already(ask, day, asked)]
            for day, asks in found[source].items()}
        for day, asks in kept[source].items():
            for ticket in {ticket for ask in asks or [] for ticket in ask['tickets']}:
                asked.setdefault(ticket, []).append(day_start(day))
    return kept


def tickets_by_day(asks: list[dict], days: list[str]) -> dict[str, list[dict] | None]:
    return {day: [ask for ask in asks if day_label(ask['at']) == day] for day in days}


def day_row(day: str, by_source: dict[str, list[dict] | None]) -> dict:
    measured = {source: asks for source, asks in by_source.items() if asks is not None}
    is_complete = len(measured) == len(SOURCES)
    categories = Counter(ask['category'] for asks in measured.values() for ask in asks)
    counts = {source: len(measured[source]) if source in measured else None for source in SOURCES}
    return {
        'day': day,
        'total': sum(categories.values()) if is_complete else None,
        'sources': counts,
        'categories': {name: categories[name] if is_complete else None for name in CATEGORIES},
        'missing': [source for source in SOURCES if source not in measured],
    }


def asks_of_kevin_report(db: sqlite3.Connection, now: float) -> dict:
    today = day_start(day_label(now))
    days = [day_label(today - DAY_SECONDS * back) for back in range(REPORT_DAYS - 1, -1, -1)]
    found = {source: posted_asks(db, metric, days) for source, metric in POSTED_SOURCES.items()}
    found[TICKETS] = tickets_by_day(ticket_asks(db, day_start(days[0])), days)
    kept = without_shared_asks(found)
    daily = [day_row(day, {source: kept[source].get(day) for source in SOURCES}) for day in days]
    return {'days': REPORT_DAYS, 'rule': RULE, 'not_measured': NOT_MEASURED, 'daily': daily}
