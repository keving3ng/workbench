import json
import sqlite3

from workbench.confirmed_close import text_is_the_creators
from workbench.hand_step import barred_labels
from workbench.prerequisites import TASK_ID_PATTERN
from workbench.result_waits import HUMAN_OWNER
from workbench.review_reasons import USER_OWNERS
from workbench.statuses import HUMAN_ACTOR, TERMINAL
from workbench.verified_done import human_hold_labels

SECURITY_FAMILY = frozenset({'security', 'security-core', 'security-review'})
STATE_KINDS = ('created', 'updated')
KEVIN_KINDS = frozenset({
    'answer_reported', 'changes_decided', 'document_answer', 'document_approve', 'document_reject',
    'document_request_changes', 'document_submit', 'kevin_hold_lifted', 'kevin_wait_lifted', 'review_decided',
    'review_withdrawn', 'step_answered',
})


def state_asks_kevin(state: dict) -> bool:
    if state.get('status') == 'review' or state.get('review_reason'):
        return True
    if state.get('question') is not None or state.get('kevin_hold'):
        return True
    if (state.get('waiting') or {}).get('owner') == HUMAN_OWNER:
        return True
    blocker = state.get('blocker')
    if not blocker:
        return False
    resolution = blocker.get('resolution') or {}
    return resolution.get('owner', USER_OWNERS[0]) in USER_OWNERS or bool(resolution.get('options'))


def event_involves_kevin(event: sqlite3.Row) -> bool:
    if event['actor'] == HUMAN_ACTOR or event['kind'] in KEVIN_KINDS:
        return True
    if event['kind'] not in (*STATE_KINDS, 'release'):
        return False
    try:
        state = json.loads(event['body'])
        return state_asks_kevin(state)
    except (AttributeError, TypeError, ValueError, RecursionError):
        return event['kind'] in STATE_KINDS


def kevin_involved(db: sqlite3.Connection, task: dict) -> bool:
    if state_asks_kevin(task) or task['dispatch_hold']:
        return True
    asked = db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind IN ('ask','ticket_decision') "
        "AND CASE WHEN json_valid(body) THEN json_extract(body,'$.task_id')=? ELSE 1 END", (task['id'],),
    ).fetchone()
    document = db.execute('SELECT 1 FROM documents WHERE task_id=?', (task['id'],)).fetchone()
    if asked or document:
        return True
    events = db.execute('SELECT kind,actor,body FROM events WHERE task_id=?', (task['id'],)).fetchall()
    unreadable = not any(event['kind'] == 'created' for event in events)
    return unreadable or any(event_involves_kevin(event) for event in events)


def named_tickets(db: sqlite3.Connection, key: str, reason: str) -> list[sqlite3.Row]:
    names = sorted(set(TASK_ID_PATTERN.findall(reason.upper())) - {key})
    rows = [db.execute('SELECT id,status,labels FROM tasks WHERE id=?', (name,)).fetchone() for name in names]
    return [row for row in rows if row is not None]


def records_as_original(body: str, key: str) -> bool:
    try:
        outcome = json.loads(body).get('cancellation')
        if not outcome or outcome['resolution'] != 'duplicate':
            return False
        return key in TASK_ID_PATTERN.findall(outcome['reason'].upper())
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return True


def is_named_as_an_original(db: sqlite3.Connection, key: str) -> bool:
    events = db.execute(
        "SELECT body FROM events WHERE kind IN ('created','updated') AND task_id!=? "
        "AND instr(body,'\"cancellation\"')>0", (key,),
    ).fetchall()
    return any(records_as_original(event['body'], key) for event in events)


def cancellation_is_kevins(task: dict) -> bool:
    outcome = task['cancellation'] or {}
    return bool(human_hold_labels(task)) or outcome.get('resolution') == 'duplicate'


def waiter_that_would_be_released(db: sqlite3.Connection, key: str) -> str:
    row = db.execute(
        'SELECT t.id FROM dependencies d JOIN tasks t ON t.id=d.task_id WHERE d.depends_on=? '
        "AND t.status NOT IN ('ready','blocked','done','cancelled') ORDER BY t.id", (key,),
    ).fetchone()
    return row['id'] if row else ''


def original_problem(db: sqlite3.Connection, task: dict, reason: str) -> str:
    originals = named_tickets(db, task['id'], reason)
    if len(originals) != 1:
        return 'cancellation.reason must name exactly one other existing ticket, the original'
    original = originals[0]
    if original['status'] in TERMINAL:
        return f"the original {original['id']} is {original['status']}, not open"
    held_on_original = human_hold_labels({'labels': json.loads(original['labels'])})
    missing = sorted(set(human_hold_labels(task)) - set(held_on_original))
    if missing:
        return f"the original {original['id']} does not carry {', '.join(missing)}"
    if is_named_as_an_original(db, task['id']):
        return f"{task['id']} is itself the original of a cancelled duplicate"
    waiter = waiter_that_would_be_released(db, task['id'])
    if waiter:
        return f'{waiter} depends on it and would stop waiting'
    return ''


def duplicate_close_problem(
    db: sqlite3.Connection, task: dict, reason: str, actor: str, authenticated: bool
) -> str:
    if not authenticated:
        return 'the request carries no agent token'
    if task['created_by'] != actor or not task['created_by_authenticated']:
        return f'{actor} did not file it with its agent token'
    if not text_is_the_creators(task):
        return 'its text or labels were edited by someone else'
    kevins = sorted((barred_labels(task['labels']) | set(human_hold_labels(task))) - SECURITY_FAMILY)
    if kevins:
        return f"it also carries {', '.join(kevins)}"
    if kevin_involved(db, task):
        return 'Kevin has acted on it, held it or been asked about it'
    return original_problem(db, task, reason)
