import json
import re
import sqlite3

from workbench.idea_to_live import BULLPEN_CLAIMED, WEEK_SECONDS, WEEKS, day_label, week_start

KEVIN = 'kevin'
UNKNOWN = 'unknown'
OTHER = 'other'
HOUR = 3600
LEON = re.compile(r'\bleon\b', re.IGNORECASE)
CLAIM_KINDS = ('claim', 'claim_resumed', 'claim_recovered', 'claim_transferred')
RULE = (
    'Shipped change: a done ticket claimed at least once by a Bullpen agent. Waiting on Kevin = time the ticket '
    'spent blocked with resolution owner user, rebuilt from its event history and summed per ticket. A block with '
    'no recorded owner or one recorded as Leon reviews is unknown, and so is the ticket. Weeks run Monday to Sunday '
    'UTC by the day the ticket reached done; the current week is partial. The weekly figure is the mean over '
    'tickets without unknown time; a week with none is unknown.'
)

SHIPPED = '''
SELECT t.id, t.completed_at FROM tasks t
WHERE t.status='done' AND t.completed_at>=:start AND t.completed_at<:end AND ''' + BULLPEN_CLAIMED + '''
ORDER BY t.completed_at
'''

STATUS_KINDS = ('created', 'updated', 'release', 'block_expired', 'dependencies_released', 'review_decided',
                'review_withdrawn', 'agent_block_classified', *CLAIM_KINDS)
HISTORY = (
    'SELECT kind, body, created_at FROM events WHERE task_id=? AND kind IN ('
    + ','.join('?' * len(STATUS_KINDS)) + ') ORDER BY id'
)


def parsed(body: str | None) -> dict:
    try:
        value = json.loads(body or '')
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def reason_of(blocker: object) -> str | None:
    return blocker.get('reason') if isinstance(blocker, dict) else None


def owner_of(blocker: object) -> str:
    if not isinstance(blocker, dict) or not isinstance(blocker.get('resolution'), dict):
        return UNKNOWN
    resolution = blocker['resolution']
    words = ' '.join(str(text or '') for text in (blocker.get('reason'), resolution.get('action'),
                                                  resolution.get('user_action')))
    if not resolution.get('owner') or LEON.search(words):
        return UNKNOWN
    return KEVIN if resolution['owner'] == 'user' else OTHER


def next_state(kind: str, body: dict, state: tuple[str, object]) -> tuple[str, object]:
    status, blocker = state
    if kind in CLAIM_KINDS:
        return 'in_progress', None
    if kind == 'release' and body.get('status') != 'blocked':
        return ('blocked', None) if status == 'classified' else ('ready', None)
    if kind == 'agent_block_classified':
        return 'classified', blocker
    new_status = body.get('status') or body.get('to')
    if isinstance(new_status, str):
        status = new_status
    return status, body.get('blocker', blocker)


class Spans:
    def __init__(self) -> None:
        self.spans: list[dict] = []
        self.open: dict | None = None

    def close(self, at: float) -> None:
        if self.open:
            self.open['hours'] = round(max(0.0, at - self.open.pop('start')) / HOUR, 2)
            self.spans.append(self.open)
            self.open = None

    def move(self, at: float, state: tuple[str, object]) -> None:
        status, blocker = state
        owner = owner_of(blocker) if status == 'blocked' else None
        if self.open and owner == self.open['owner'] and reason_of(blocker) == reason_of(self.open['blocker']):
            return
        self.close(at)
        if owner:
            self.open = {'from': day_label(at), 'owner': owner, 'blocker': blocker, 'start': at}

    def resumed(self, body: dict) -> None:
        if self.spans and body.get('from') == 'blocked' and self.spans[-1]['blocker'] is None:
            self.spans[-1].update(owner=owner_of(body.get('blocker')), blocker=body.get('blocker'))


def ticket_spans(db: sqlite3.Connection, task_id: str, completed_at: float) -> list[dict]:
    spans = Spans()
    state: tuple[str, object] = ('ready', None)
    for event in db.execute(HISTORY, (task_id, *STATUS_KINDS)):
        body = parsed(event['body'])
        state = next_state(event['kind'], body, state)
        spans.move(event['created_at'], state)
        if event['kind'] == 'claim_resumed':
            spans.resumed(body)
    spans.close(completed_at)
    return [{'from': span['from'], 'owner': span['owner'], 'hours': span['hours'],
             'reason': reason_of(span['blocker'])} for span in spans.spans]


def ticket_row(db: sqlite3.Connection, task_id: str, completed_at: float) -> dict:
    spans = ticket_spans(db, task_id, completed_at)
    hours = {owner: round(sum(s['hours'] for s in spans if s['owner'] == owner), 2) for owner in (KEVIN, UNKNOWN)}
    return {'id': task_id, 'kevin_hours': hours[KEVIN], 'unknown_hours': hours[UNKNOWN],
            'waiting_hours': None if any(s['owner'] == UNKNOWN for s in spans) else hours[KEVIN], 'blocks': spans}


def week_row(start: float) -> dict:
    return {'week': day_label(start), 'shipped': 0, 'known': 0, 'unknown': 0,
            'total_hours': None, 'mean_hours': None, 'tickets': []}


def finish(week: dict) -> dict:
    known = [ticket['waiting_hours'] for ticket in week['tickets'] if ticket['waiting_hours'] is not None]
    week.update(shipped=len(week['tickets']), known=len(known), unknown=len(week['tickets']) - len(known))
    if known:
        week['total_hours'] = round(sum(known), 1)
        week['mean_hours'] = round(sum(known) / len(known), 1)
    return week


def waiting_on_kevin_report(db: sqlite3.Connection, now: float) -> dict:
    current = week_start(now)
    starts = [current - WEEK_SECONDS * back for back in range(WEEKS - 1, -1, -1)]
    weeks = {start: week_row(start) for start in starts}
    for task in db.execute(SHIPPED, {'start': starts[0], 'end': current + WEEK_SECONDS}).fetchall():
        weeks[week_start(task['completed_at'])]['tickets'].append(ticket_row(db, task['id'], task['completed_at']))
    return {'weeks': WEEKS, 'rule': RULE, 'weekly': [finish(week) for week in weeks.values()]}
