import sqlite3

from workbench.idea_to_live import BULLPEN_CLAIMED, WEEK_SECONDS, WEEKS, day_label, week_start
from workbench.spend import BULLPEN
from workbench.usage_rows import TABLE, TOKEN_FIELDS

SOURCE = 'ccusage-style estimate: list-price dollars from token counts in the usage rows Bullpen reports per ticket'
RULE = (
    'Estimate, not a bill: no provider billing source is used. Shipped change: a done ticket claimed at least once '
    'by a Bullpen agent, counted in the week (Monday to Sunday UTC) it reached done; the current week is partial. '
    'Usage per ticket: the sum of estimated_cost_usd over every row Bullpen filed under that ticket, whenever it was '
    'recorded. A ticket with no usage row, or with a row whose estimate is unknown, is unknown. The weekly figure '
    'is the mean over tickets with a known estimate; a week with none is unknown.'
)

TOKENS = ' + '.join(TOKEN_FIELDS)
UNKNOWN_TOKENS = ' OR '.join(f'{field} IS NULL' for field in TOKEN_FIELDS)
SHIPPED = f'''
SELECT t.id, t.completed_at, COUNT(u.task_id) AS usage_rows,
  SUM(u.estimated_cost_usd IS NULL) AS unknown_cost_rows, SUM(u.estimated_cost_usd) AS usd,
  SUM({UNKNOWN_TOKENS}) AS unknown_token_rows, SUM({TOKENS}) AS tokens,
  SUM(u.quality_flags IS NOT NULL AND u.quality_flags != '[]') AS flagged_rows
FROM tasks t LEFT JOIN {TABLE} u ON u.task_id=t.id AND u.reporter='{BULLPEN}'
WHERE t.status='done' AND t.completed_at>=:start AND t.completed_at<:end AND {BULLPEN_CLAIMED}
GROUP BY t.id ORDER BY t.completed_at
'''


def ticket_row(task: sqlite3.Row) -> dict:
    known = task['usage_rows'] > 0 and not task['unknown_cost_rows']
    tokens_known = task['usage_rows'] > 0 and not task['unknown_token_rows']
    return {'id': task['id'], 'usage_rows': task['usage_rows'], 'flagged_rows': task['flagged_rows'] or 0,
            'estimated_usd': round(task['usd'], 2) if known else None,
            'tokens': task['tokens'] if tokens_known else None}


def week_row(start: float) -> dict:
    return {'week': day_label(start), 'shipped': 0, 'known': 0, 'unknown': 0,
            'mean_usd': None, 'total_usd': None, 'tickets': []}


def finish(week: dict) -> dict:
    tickets = week['tickets']
    known = [ticket['estimated_usd'] for ticket in tickets if ticket['estimated_usd'] is not None]
    week.update(shipped=len(tickets), known=len(known), unknown=len(tickets) - len(known))
    if known:
        week.update(mean_usd=round(sum(known) / len(known), 2), total_usd=round(sum(known), 2))
    return week


def claude_usage_report(db: sqlite3.Connection, now: float) -> dict:
    current = week_start(now)
    starts = [current - WEEK_SECONDS * back for back in range(WEEKS - 1, -1, -1)]
    weeks = {start: week_row(start) for start in starts}
    for task in db.execute(SHIPPED, {'start': starts[0], 'end': current + WEEK_SECONDS}):
        weeks[week_start(task['completed_at'])]['tickets'].append(ticket_row(task))
    return {'weeks': WEEKS, 'estimate': True, 'source': SOURCE, 'rule': RULE,
            'weekly': [finish(week) for week in weeks.values()]}
