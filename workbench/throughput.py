import sqlite3

from workbench.idea_to_live import BULLPEN_CLAIMED, DAY_SECONDS, day_label

REPORT_DAYS = 30
RULE = (
    'Changes shipped: tickets Bullpen claimed that reached done, counted on the UTC day they reached done. '
    'Research and proposal tickets are not changes. A day with none counts as zero.'
)

SHIPPED_TIMES = '''SELECT t.completed_at FROM tasks t WHERE t.status='done' AND t.completed_at IS NOT NULL
  AND t.work_type NOT IN ('research','proposal') AND ''' + BULLPEN_CLAIMED


def shipped_per_day_report(db: sqlite3.Connection, now: float) -> dict:
    shipped: dict[str, int] = {}
    earliest = now
    for row in db.execute(SHIPPED_TIMES):
        day = day_label(row['completed_at'])
        shipped[day] = shipped.get(day, 0) + 1
        earliest = min(earliest, row['completed_at'])
    if not shipped:
        return {'rule': RULE, 'daily': []}
    first = max(earliest - earliest % DAY_SECONDS, now - now % DAY_SECONDS - (REPORT_DAYS - 1) * DAY_SECONDS)
    days = [day_label(first + step * DAY_SECONDS) for step in range(int((now - first) // DAY_SECONDS) + 1)]
    return {'rule': RULE, 'daily': [{'day': day, 'shipped': shipped.get(day, 0)} for day in days]}
