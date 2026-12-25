import json
import re
import sqlite3
import statistics
import time

DAY_SECONDS = 86400
WEEK_SECONDS = 7 * DAY_SECONDS
EPOCH_TO_MONDAY = 4 * DAY_SECONDS
WEEKS = 4
RELEASE_ID = re.compile(r'\b[0-9a-f]{32}\b')
RULE = (
    'Bullpen-shipped ticket: done, and claimed at least once by a Bullpen agent (actor bullpen or bullpen-*). '
    'Idea to live = the first delivery receipt carrying a release_id minus the ticket creation time; without a '
    'receipt, a result that names a release id counts from the time the ticket was done. Weeks run '
    'Monday to Sunday UTC by the day the ticket reached done; the current week is partial. The weekly median uses '
    'tickets with a release link; a week with none is unknown, and tickets without one are counted as missing.'
)

BULLPEN_CLAIMED = '''EXISTS(SELECT 1 FROM events e WHERE e.task_id=t.id AND e.kind IN ('claim','claim_resumed')
             AND (e.actor='bullpen' OR e.actor LIKE 'bullpen-%'))'''

SHIPPED_TASKS = '''
SELECT t.id, t.created_at, t.completed_at, t.result,
  (SELECT min(e.created_at) FROM events e WHERE e.task_id=t.id AND e.kind='task_delivered' AND json_valid(e.body)
     AND trim(coalesce(json_extract(e.body,'$.release_id'),''))!='') AS live_at
FROM tasks t WHERE t.status='done' AND t.completed_at>=:start AND t.completed_at<:end
  AND ''' + BULLPEN_CLAIMED + '''
ORDER BY t.completed_at
'''


def events_by_task(db: sqlite3.Connection, task_ids: list[str], kinds: tuple[str, ...]) -> dict[str, list[sqlite3.Row]]:
    marks = ','.join('?' * len(kinds))
    rows = db.execute(
        f'''SELECT task_id, kind, body, created_at FROM events
            WHERE task_id IN (SELECT value FROM json_each(?)) AND kind IN ({marks}) ORDER BY id''',
        (json.dumps(task_ids), *kinds),
    )
    grouped: dict[str, list[sqlite3.Row]] = {task_id: [] for task_id in task_ids}
    for row in rows:
        grouped[row['task_id']].append(row)
    return grouped


def names_a_release(result: str | None) -> bool:
    text = result or ''
    lowered = text.lower()
    return 'release' in lowered and 'not released' not in lowered and RELEASE_ID.search(text) is not None


def week_start(timestamp: float) -> float:
    return timestamp - (timestamp - EPOCH_TO_MONDAY) % WEEK_SECONDS


def day_label(timestamp: float) -> str:
    return time.strftime('%Y-%m-%d', time.gmtime(timestamp))


def week_row(start: float) -> dict:
    return {'week': day_label(start), 'shipped': 0, 'linked': 0, 'missing_release': 0,
            'median_hours': None, 'tickets': []}


def idea_to_live_report(db: sqlite3.Connection, now: float) -> dict:
    current = week_start(now)
    starts = [current - WEEK_SECONDS * back for back in range(WEEKS - 1, -1, -1)]
    weeks = {start: week_row(start) for start in starts}
    hours: dict[float, list[float]] = {start: [] for start in starts}
    for task in db.execute(SHIPPED_TASKS, {'start': starts[0], 'end': current + WEEK_SECONDS}):
        start = week_start(task['completed_at'])
        week = weeks[start]
        week['shipped'] += 1
        live_at = task['live_at']
        if live_at is None and names_a_release(task['result']):
            live_at = task['completed_at']
        ticket = {'id': task['id'], 'created_at': task['created_at'], 'live_at': live_at, 'hours': None}
        if live_at is None:
            week['missing_release'] += 1
        else:
            elapsed = max(0.0, live_at - task['created_at']) / 3600
            ticket['hours'] = round(elapsed, 1)
            week['linked'] += 1
            hours[start].append(elapsed)
        week['tickets'].append(ticket)
    for start, week in weeks.items():
        if hours[start]:
            week['median_hours'] = round(statistics.median(hours[start]), 1)
    return {'weeks': WEEKS, 'rule': RULE, 'weekly': list(weeks.values())}
