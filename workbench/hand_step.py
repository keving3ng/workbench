import json
import re
import sqlite3

from workbench.blockers import QUESTION_KINDS
from workbench.errors import require
from workbench.statuses import AGENT_CLOSED
from workbench.verified_done import HELD_LABEL_PREFIX, HOLD_LABELS, label_keys, security_marked

HAND_STEP_DONE = 'hand_step_done'
HAND_STEP_KIND = 'hands_on'
HAND_STEP_LABELS = frozenset({'human-step', 'human-only'})
KEVIN_ONLY_LABELS = frozenset({'security', 'security-core', 'decision', 'design-choice', 'human-signoff'})
OTHER_KINDS = frozenset(QUESTION_KINDS) - {HAND_STEP_KIND}
HELD_PREFIXES = ('held:', HELD_LABEL_PREFIX)
SAYS_DONE = re.compile(r'\bdone\b', re.IGNORECASE)
BARE_DONE = re.compile(r'done[\s.!,;:\u2026]*', re.IGNORECASE)
NOT_A_YES = re.compile(
    r'[?\uff1f]|n[\'\u2019]t\b|\b(not|no|never|cannot|cant|dont|didnt|doesnt|isnt|hasnt|havent|wont)\b',
    re.IGNORECASE,
)
ASK_WHICH_STEP = 'ask Kevin which step his done answers'


def hand_step_problem(task: dict) -> str:
    if task['status'] != 'blocked':
        return 'the ticket is not blocked'
    resolution = (task['blocker'] or {}).get('resolution') or {}
    if resolution.get('owner') != 'user':
        return 'the blocker resolution owner is not user'
    keys = label_keys(task['labels'])
    barred = keys & (KEVIN_ONLY_LABELS | HOLD_LABELS) | security_marked(task['labels'])
    barred |= {key for key in keys if key.startswith(HELD_PREFIXES)}
    if barred:
        return f"label {', '.join(sorted(barred))} keeps this ticket with Kevin"
    kind = resolution.get('kind')
    if kind in OTHER_KINDS:
        return f'blocker kind {kind} is not a step done by hand'
    if kind != HAND_STEP_KIND and not keys & HAND_STEP_LABELS:
        return 'it has neither blocker kind hands_on nor a human-step or human-only label'
    return ''


def open_hand_steps(db: sqlite3.Connection) -> list[str]:
    rows = db.execute("SELECT id,status,labels,blocker FROM tasks WHERE status='blocked' ORDER BY id").fetchall()
    tasks = [
        {**dict(row), 'labels': json.loads(row['labels']), 'blocker': json.loads(row['blocker'] or 'null')}
        for row in rows
    ]
    return [task['id'] for task in tasks if not hand_step_problem(task)]


def names_ticket(words: str, task_id: str) -> bool:
    return re.search(rf'(?<![\w-]){re.escape(task_id)}(?![\w-])', words, re.IGNORECASE) is not None


def recorded_steps(db: sqlite3.Connection, task_id: str, message_id: str) -> str | None:
    row = db.execute(
        "SELECT json_extract(body,'$.steps_words') AS words FROM events WHERE task_id=? AND kind='answer_reported' "
        "AND json_extract(body,'$.steps_message_id')=? ORDER BY words IS NULL, id DESC LIMIT 1",
        (task_id, message_id),
    ).fetchone()
    return None if row is None else row['words'] or ''


def tied_to_step(db: sqlite3.Connection, task_id: str, answer: dict) -> bool:
    reply = answer.get('in_reply_to')
    if reply and recorded_steps(db, task_id, reply) is not None:
        return True
    if names_ticket(answer['words'], task_id):
        return True
    attested = (
        answer.get('bare_done_only_ask') is True
        and answer.get('steps_message_id')
        and answer.get('steps_words')
    )
    return bool(attested and BARE_DONE.fullmatch(answer['words']) and open_hand_steps(db) == [task_id])


def answer_spent(db: sqlite3.Connection, task_id: str, answer: dict) -> bool:
    rows = db.execute(
        "SELECT task_id FROM events WHERE kind=? AND json_extract(body,'$.answer.message_id')=?",
        (AGENT_CLOSED, answer['message_id']),
    ).fetchall()
    used_on = {row['task_id'] for row in rows}
    return task_id in used_on or (bool(used_on) and not names_ticket(answer['words'], task_id))


def require_hand_step_answer(db: sqlite3.Connection, task: dict, answer: dict, kevin_spoke_at: int) -> None:
    key = task['id']
    require(
        answer.get('task_version') == task['version'] and answer['answer_id'] > kevin_spoke_at,
        f'That answer is older than the last change to {key} or what Kevin said on it: report what he said since',
        403,
        ASK_WHICH_STEP,
    )
    require(not answer_spent(db, key, answer), 'That answer already closed a ticket and cannot close again', 403,
            ASK_WHICH_STEP)
    words = answer['words']
    require(
        SAYS_DONE.search(words) is not None and NOT_A_YES.search(words) is None,
        "Kevin's words do not say the step is done",
        403,
        ASK_WHICH_STEP,
    )
    require(tied_to_step(db, key, answer), f'Nothing ties that answer to the step on {key}', 403, ASK_WHICH_STEP)
