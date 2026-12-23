import re
import sqlite3
from datetime import UTC, datetime, timedelta

RESTRICTION = re.compile(
    r'\b(?:test(?:s| suite)?(?: line| file| case| loc| size)? (?:budget|ceiling|cap)|'
    r'max test (?:lines|files|cases)|duplicate test (?:name|method)s?|'
    r'test suite breaks the testing rules|test (?:lines|files|cases), budget|'
    r'test (?:suite|loc) (?:is .{1,35}over|exceeds)|'
    r'(?:snapshots?|skipped tests?) (?:banned|forbidden|not allowed)|'
    r'test (?:policy|restriction)s? (?:blocked|rejected|prevented)|'
    r'test (?:lines|cases|files) (?:exceed|over))\b',
    re.IGNORECASE,
)


def classification(reason: str) -> str:
    return 'test_policy' if RESTRICTION.search(reason.replace('-', ' ').replace('_', ' ')) else 'other'


def restriction_report(db: sqlite3.Connection, now: datetime) -> dict:
    today = now.astimezone(UTC).date()
    days = {(today - timedelta(days=n)).isoformat(): [0, 0] for n in range(7)}
    rows = db.execute(
        """SELECT date(created_at,'unixepoch') AS day, SUM(body='test_policy'), COUNT(*)
           FROM events WHERE kind='agent_block_classified' AND created_at >= unixepoch(?)
           GROUP BY day""",
        (min(days),),
    )
    for day, count, total in rows:
        if day in days:
            days[day] = [count, total]
    daily = [{'day': day, 'blocked': n if total else None, 'observed': total} for day, (n, total) in days.items()]
    observed = sum(row['observed'] for row in daily)
    blocked = sum(row['blocked'] or 0 for row in daily)
    return {'blocked': blocked if observed else None, 'observed': observed, 'daily': daily}
