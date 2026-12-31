import json
import re
import sqlite3

from workbench.blockers import is_release_wait
from workbench.idea_to_live import BULLPEN_CLAIMED, WEEK_SECONDS, WEEKS, day_label, events_by_task, week_start

REVIEW_FINDING = re.compile(r'\b(findings?|gauntlet|reviewer|code review)\b', re.IGNORECASE)
REWORK = 'rework'
UNKNOWN = 'unknown'
RULE = (
    'Shipped change: a ticket claimed at least once by a Bullpen agent, counted in the week (Monday to Sunday UTC) '
    'of its first move to done. Rework: after that first done the ticket went back to ready, or was blocked with a '
    'blocker naming a review finding (finding, Gauntlet, reviewer or code review); a block that only waits for a '
    'release is not rework. A later block without a readable '
    'blocker, or a done ticket with no done event in its history, is unknown. The weekly share is rework over '
    'tickets with a known answer; a week with none is unknown. Recent weeks can still gain rework.'
)

STATUS_KINDS = ('created', 'updated', 'auto_done', 'review_decided')
DONE_EVENT = '''(e.kind='auto_done' OR (e.kind IN ('created','updated','review_decided') AND json_valid(e.body)
  AND coalesce(json_extract(e.body,'$.status'),json_extract(e.body,'$.to'))='done'))'''
CANDIDATES = '''
SELECT t.id, t.completed_at FROM tasks t
WHERE ''' + BULLPEN_CLAIMED + '''
  AND ((t.status='done' AND t.completed_at>=:start AND t.completed_at<:end)
    OR EXISTS(SELECT 1 FROM events e WHERE e.task_id=t.id AND e.created_at>=:start AND e.created_at<:end
              AND ''' + DONE_EVENT + '''))
ORDER BY t.id
'''


def parsed(body: str | None) -> dict:
    try:
        value = json.loads(body or '')
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def status_of(kind: str, body: dict) -> str | None:
    if kind == 'auto_done':
        return 'done'
    status = body.get('to') if kind == 'review_decided' else body.get('status')
    return status if isinstance(status, str) else None


def blocker_words(blocker: object) -> str:
    if not isinstance(blocker, dict):
        return ''
    resolution = blocker.get('resolution') if isinstance(blocker.get('resolution'), dict) else {}
    parts = (blocker.get('cause'), blocker.get('reason'), resolution.get('action'), resolution.get('user_action'))
    return ' '.join(str(part) for part in parts if part).strip()


def reopening(status: str, body: dict) -> str | None:
    if status == 'ready':
        return REWORK
    if status != 'blocked':
        return None
    blocker = body.get('blocker')
    if isinstance(blocker, dict) and is_release_wait(blocker):
        return None
    words = blocker_words(blocker)
    if not words:
        return UNKNOWN
    return REWORK if REVIEW_FINDING.search(words) else None


def ticket_row(events: list[sqlite3.Row], task_id: str, completed_at: float | None) -> dict:
    first_done = None
    signals: list[dict] = []
    for event in events:
        body = parsed(event['body'])
        status = status_of(event['kind'], body)
        if first_done is None:
            first_done = event['created_at'] if status == 'done' else None
            continue
        signal = reopening(status or '', body)
        if signal:
            reason = body.get('blocker', {}).get('reason') if isinstance(body.get('blocker'), dict) else None
            signals.append({'at': day_label(event['created_at']), 'to': status, 'signal': signal, 'reason': reason})
    kinds = {signal['signal'] for signal in signals}
    rework = True if REWORK in kinds else None if UNKNOWN in kinds or first_done is None else False
    return {'id': task_id, 'first_done': first_done if first_done is not None else completed_at,
            'rework': rework, 'reopened': signals}


def week_row(start: float) -> dict:
    return {'week': day_label(start), 'shipped': 0, 'known': 0, 'unknown': 0, 'rework': 0,
            'rework_pct': None, 'tickets': []}


def finish(week: dict) -> dict:
    tickets = week['tickets']
    known = [ticket for ticket in tickets if ticket['rework'] is not None]
    rework = sum(1 for ticket in known if ticket['rework'])
    week.update(shipped=len(tickets), known=len(known), unknown=len(tickets) - len(known), rework=rework)
    if known:
        week['rework_pct'] = round(100 * rework / len(known), 1)
    return week


def rework_report(db: sqlite3.Connection, now: float) -> dict:
    current = week_start(now)
    starts = [current - WEEK_SECONDS * back for back in range(WEEKS - 1, -1, -1)]
    weeks = {start: week_row(start) for start in starts}
    window = {'start': starts[0], 'end': current + WEEK_SECONDS}
    tasks = db.execute(CANDIDATES, window).fetchall()
    events = events_by_task(db, [task['id'] for task in tasks], STATUS_KINDS)
    for task in tasks:
        ticket = ticket_row(events[task['id']], task['id'], task['completed_at'])
        if ticket['first_done'] is None or not window['start'] <= ticket['first_done'] < window['end']:
            continue
        weeks[week_start(ticket['first_done'])]['tickets'].append(ticket)
    return {'weeks': WEEKS, 'rule': RULE, 'weekly': [finish(week) for week in weeks.values()]}
