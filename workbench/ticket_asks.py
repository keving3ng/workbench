import json
import re
import sqlite3

from workbench.ask_rows import APPROVAL, CLOSING, DECISION, MANUAL_STEP
from workbench.idea_to_live import DAY_SECONDS
from workbench.review_reasons import HUMAN_ACTOR, REVIEW_REASONS, SECURITY_CLOSE, USER_OWNERS
from workbench.waiting_on_kevin import LEON, STATUS_KINDS, next_state, parsed

REPEAT_SECONDS = 7 * DAY_SECONDS
CLOSED_BY_ITSELF = 'auto_done'
AFTER_RELEASE = 'release'
CLOSED_AT_ONCE_SECONDS = 60
CLOSING_WORDS = re.compile(
    r'\b(mark\b.*\bdone|(may|can|to|should)\b.{0,40}\bclosed?|^\W*(\d\.\s*)?close\b|confirms? closing)', re.IGNORECASE)
APPROVAL_WORDS = re.compile(r'\b(approv\w*|say yes|ok to|sign.?off|permission)\b', re.IGNORECASE)
STEP_WORDS = re.compile(
    r'^\W*(\d\.\s*)?(run|install|join|open|sign in|paste|plug|follow|make|gh|ssh|bash)\b', re.IGNORECASE)
ASKED_ELSEWHERE = re.compile(r'\bwhen (asked|leon asks)\b|\bin the\b.{0,60}\bthread\b|\bthread .{0,60}:', re.IGNORECASE)
KIND_CATEGORY = {
    'money_or_player_data': APPROVAL,
    'access_or_login': APPROVAL,
    'destructive_or_first_publish': APPROVAL,
    'hands_on': MANUAL_STEP,
    'product_direction': DECISION,
}
ASK_EVENTS = '''
SELECT e.task_id, e.kind, e.actor, e.body, e.created_at FROM events e
WHERE e.task_id IN (SELECT task_id FROM events WHERE created_at>=:start AND task_id IS NOT NULL)
  AND e.kind IN (SELECT value FROM json_each(:kinds))
ORDER BY e.task_id, e.id
'''


def blocker_category(blocker: dict) -> str:
    resolution = blocker['resolution']
    step = str(resolution.get('user_action') or resolution.get('action') or '')
    if CLOSING_WORDS.search(step):
        return CLOSING
    if resolution.get('kind') in KIND_CATEGORY:
        return KIND_CATEGORY[resolution['kind']]
    if APPROVAL_WORDS.search(step):
        return APPROVAL
    if STEP_WORDS.search(step):
        return MANUAL_STEP
    return DECISION if blocker.get('cause') == 'user_input' else MANUAL_STEP


def is_for_kevin(blocker: object) -> bool:
    if not isinstance(blocker, dict) or not isinstance(blocker.get('resolution'), dict):
        return False
    resolution = blocker['resolution']
    words = ' '.join(str(text or '') for text in (blocker.get('reason'), resolution.get('action'),
                                                  resolution.get('user_action')))
    if LEON.search(words) or ASKED_ELSEWHERE.search(words):
        return False
    return resolution.get('owner') in USER_OWNERS


def category_asked(status: str, blocker: object, review_reason: object) -> str | None:
    if status == 'blocked' and is_for_kevin(blocker):
        return blocker_category(blocker)
    if status == 'review' and review_reason == SECURITY_CLOSE:
        return CLOSING
    if status == 'review':
        return DECISION if review_reason in REVIEW_REASONS else APPROVAL
    return None


class TicketReplay:
    def __init__(self) -> None:
        self.state: tuple[str, object] = ('ready', None)
        self.review_reason: object = None
        self.waiting: str | None = None
        self.last_asked: dict[str, float] = {}

    def ask_from(self, event: sqlite3.Row) -> str | None:
        body = parsed(event['body'])
        self.state = next_state(event['kind'], body, self.state)
        self.review_reason = body.get('review_reason', self.review_reason) if self.state[0] == 'review' else None
        category = category_asked(self.state[0], self.state[1], self.review_reason)
        if category is not None and self.state[0] == 'review' and body.get('via') == AFTER_RELEASE:
            category = CLOSING
        is_new = category is not None and self.waiting is None and event['actor'] != HUMAN_ACTOR
        self.waiting = category
        if category is None or not is_new:
            return None
        repeated = event['created_at'] - self.last_asked.get(category, 0) < REPEAT_SECONDS
        self.last_asked[category] = event['created_at']
        return None if repeated else category

    def close_at(self, closed_at: float) -> None:
        self.state = ('done', None)
        self.waiting = None
        self.last_asked = {category: at for category, at in self.last_asked.items()
                           if closed_at - at >= CLOSED_AT_ONCE_SECONDS}


def was_closed_at_once(ask: dict, closed: sqlite3.Row) -> bool:
    return ask['tickets'] == [closed['task_id']] and closed['created_at'] - ask['at'] < CLOSED_AT_ONCE_SECONDS


def ticket_asks(db: sqlite3.Connection, start: float) -> list[dict]:
    replays: dict[str, TicketReplay] = {}
    asks: list[dict] = []
    for event in db.execute(ASK_EVENTS, {'start': start, 'kinds': json.dumps((*STATUS_KINDS, CLOSED_BY_ITSELF))}):
        replay = replays.setdefault(event['task_id'], TicketReplay())
        if event['kind'] == CLOSED_BY_ITSELF:
            replay.close_at(event['created_at'])
            asks = [ask for ask in asks if not was_closed_at_once(ask, event)]
            continue
        category = replay.ask_from(event)
        if category and event['created_at'] >= start:
            asks.append({'at': event['created_at'], 'category': category, 'tickets': [event['task_id']]})
    return asks
