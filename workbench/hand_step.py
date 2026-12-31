import json
import re
import sqlite3

from workbench.blockers import QUESTION_KINDS
from workbench.boardroom import PROCEED, answer_effect
from workbench.errors import require
from workbench.review_reasons import USER_OWNERS
from workbench.statuses import AGENT_CLOSED, HUMAN_ACTOR, TERMINAL
from workbench.verified_done import HELD_LABEL_PREFIX, HOLD_LABELS, label_keys, security_marked

HAND_STEP_DONE = 'hand_step_done'
HAND_STEP_KIND = 'hands_on'
STEP_ANSWERED = 'step_answered'
HAND_STEP_LABELS = frozenset({'human-step', 'human-only'})
KEVIN_ONLY_LABELS = frozenset({
    'security', 'security-core', 'decision', 'design-choice', 'human-signoff', 'human', 'privacy', 'money',
    'player-data', 'access', 'sign-in', 'destructive', 'first-publish', 'product-direction',
})
OTHER_KINDS = frozenset(QUESTION_KINDS) - {HAND_STEP_KIND}
HELD_PREFIXES = ('held:', HELD_LABEL_PREFIX)
DECISION_LABELS = frozenset({'decision', 'design-choice'})
DECISION_KIND = 'product_direction'
OPTIONS_MARK = 'options to choose from'
STOPPED_REASON = 'Kevin stopped the ticket'
SETTLED_REASON = 'Kevin changed the ticket on the web'
PAUSE_REASONS = ('project paused', 'project resumed')
ASK_WHICH_STEP = 'ask Kevin which step his done answers'
ASK_AGAIN = 'move the ticket to ready, claim it and ask again with file_question in new words'
MAX_EVENT_ID = 2**63 - 1


def barred_labels(labels: list[str]) -> set[str]:
    keys = label_keys(labels)
    held = {key for key in keys if key.startswith(HELD_PREFIXES)}
    return keys & (KEVIN_ONLY_LABELS | HOLD_LABELS) | security_marked(labels) | held


def barred_marks(blocker: dict | None) -> set[str]:
    resolution = (blocker or {}).get('resolution') or {}
    kind = resolution.get('kind')
    marks = {f'blocker kind {kind}'} if kind in OTHER_KINDS else set()
    return marks | {OPTIONS_MARK} if resolution.get('options') else marks


def label_problem(task: dict) -> str:
    barred = barred_labels(task['labels'])
    return f"label {', '.join(sorted(barred))} keeps this ticket with Kevin" if barred else ''


def hand_step_problem(task: dict) -> str:
    if task['status'] != 'blocked':
        return 'the ticket is not blocked'
    resolution = (task['blocker'] or {}).get('resolution') or {}
    if resolution.get('owner') != 'user':
        return 'the blocker resolution owner is not user'
    barred = label_problem(task)
    if barred:
        return barred
    marks = barred_marks(task['blocker'])
    if marks:
        return f"{', '.join(sorted(marks))} is not a step done by hand"
    if resolution.get('kind') != HAND_STEP_KIND and not label_keys(task['labels']) & HAND_STEP_LABELS:
        return 'it has neither blocker kind hands_on nor a human-step or human-only label'
    return ''


def recorded_states(db: sqlite3.Connection, task_id: str) -> list[tuple[str, dict]]:
    rows = db.execute(
        "SELECT actor,body FROM events WHERE task_id=? AND kind IN ('created','updated','release') "
        'AND json_valid(body) ORDER BY id',
        (task_id,),
    ).fetchall()
    states = [(row['actor'], json.loads(row['body'])) for row in rows]
    return [(actor, body) for actor, body in states if isinstance(body, dict)]


def unanswered_question_marks(db: sqlite3.Connection, task_id: str) -> set[str]:
    rows = db.execute(
        "SELECT q.body FROM boardroom_records q WHERE q.kind='ask' AND json_extract(q.body,'$.question') "
        "AND json_extract(q.body,'$.task_id')=? "
        "AND NOT EXISTS (SELECT 1 FROM boardroom_records w WHERE w.kind='ask_withdrawal' AND w.subject_key=q.id "
        "AND w.created_by=? AND json_extract(w.body,'$.reason') NOT IN (?,?)) "
        "AND NOT EXISTS (SELECT 1 FROM events e WHERE e.kind='ask_resolved' AND json_extract(e.body,'$.ask')=q.id "
        "AND json_extract(e.body,'$.telegram_user_id') IS NOT NULL)",
        (task_id, HUMAN_ACTOR, STOPPED_REASON, SETTLED_REASON),
    ).fetchall()
    marks = set()
    for row in rows:
        question = json.loads(row['body'])
        marks |= barred_marks({'resolution': {'kind': question.get('kind'), 'options': question.get('options')}})
    return marks


def kevin_removes(actor: str, body: dict) -> bool:
    return actor == HUMAN_ACTOR and body.get('reason') not in PAUSE_REASONS and not body.get('kevin_hold')


def history_problem(db: sqlite3.Connection, task_id: str) -> str:
    pinned = set()
    for actor, body in recorded_states(db, task_id):
        for field, read, empty in (('labels', barred_labels, []), ('blocker', barred_marks, {})):
            before = read(body.get(f'previous_{field}') or empty)
            now = read(body.get(field) or empty)
            pinned |= before
            if field in body and kevin_removes(actor, body):
                pinned -= before - now
            pinned |= now
    pinned |= unanswered_question_marks(db, task_id)
    if not pinned:
        return ''
    return f"it once had {', '.join(sorted(pinned))}, and Kevin did not remove that himself"


def waits_on_kevin_or_hands(row: sqlite3.Row) -> bool:
    keys = label_keys(json.loads(row['labels']))
    blocker = json.loads(row['blocker'] or 'null')
    resolution = (blocker or {}).get('resolution') or {}
    if keys & DECISION_LABELS or resolution.get('options') or resolution.get('kind') == DECISION_KIND:
        return False
    if keys & HAND_STEP_LABELS:
        return True
    return row['status'] == 'blocked' and bool(blocker) and resolution.get('owner', USER_OWNERS[0]) in USER_OWNERS


def other_open_items(db: sqlite3.Connection, task_id: str) -> bool:
    rows = db.execute(
        'SELECT status,labels,blocker FROM tasks WHERE id!=? AND status NOT IN (?,?)', (task_id, *TERMINAL),
    )
    return any(waits_on_kevin_or_hands(row) for row in rows)


def names_ticket(words: str, task_id: str) -> bool:
    return re.search(rf'(?<![\w-]){re.escape(task_id)}(?![\w-])', words, re.IGNORECASE) is not None


def says_done(words: str, task_id: str) -> bool:
    key = re.escape(task_id)
    claim = rf'(done|all done|it[\'\u2019]s done|done {key}|{key} done|{key} is done|done with {key})'
    return re.fullmatch(rf'((yes|ok)([,.!]\s*|\s+))?{claim}[.!]*', words, re.IGNORECASE) is not None


def recorded_steps(db: sqlite3.Connection, task_id: str, message_id: str, answer: dict) -> str:
    row = db.execute(
        "SELECT json_extract(body,'$.steps_words') FROM events WHERE task_id=? AND kind='answer_reported' "
        "AND id<? AND json_extract(body,'$.message_id')!=? AND json_extract(body,'$.steps_message_id')=? "
        "AND json_extract(body,'$.steps_words') IS NOT NULL ORDER BY id DESC LIMIT 1",
        (task_id, answer['answer_id'], answer['message_id'], message_id),
    ).fetchone()
    return row[0] if row else ''


def steps_outdated(db: sqlite3.Connection, task_id: str, message_id: str, answer: dict) -> bool:
    first = db.execute(
        "SELECT id,body FROM events WHERE task_id=? AND kind='answer_reported' AND id<? "
        "AND json_extract(body,'$.steps_message_id')=? ORDER BY id LIMIT 1",
        (task_id, answer['answer_id'], message_id),
    ).fetchone()
    if not first:
        return False
    moved = db.execute(
        "SELECT 1 FROM events WHERE task_id=? AND id>? AND kind IN ('updated','release') AND json_valid(body) "
        "AND (json_type(body,'$.blocker') IS NOT NULL OR json_type(body,'$.question') IS NOT NULL)",
        (task_id, first['id']),
    ).fetchone()
    return bool(moved) or json.loads(first['body']).get('task_blocker') != answer.get('task_blocker')


def steps_given_elsewhere(db: sqlite3.Connection, task_id: str, message_id: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM events e JOIN tasks t ON t.id=e.task_id WHERE e.kind='answer_reported' AND e.task_id!=? "
        "AND t.status NOT IN (?,?) AND json_extract(e.body,'$.steps_message_id')=?",
        (task_id, *TERMINAL, message_id),
    ).fetchone()
    return row is not None


def steps_words_for(db: sqlite3.Connection, task_id: str, answer: dict) -> str:
    reply = answer.get('in_reply_to')
    if not reply:
        return answer.get('steps_words', '')
    earlier = recorded_steps(db, task_id, reply, answer)
    if earlier:
        return earlier
    return answer.get('steps_words', '') if answer.get('steps_message_id') == reply else ''


def stated_only_ask(answer: dict) -> bool:
    attested = (
        answer.get('bare_done_only_ask') is True
        and answer.get('steps_message_id')
        and answer.get('steps_words')
    )
    return bool(attested)


def tied_to_step(db: sqlite3.Connection, task_id: str, answer: dict) -> bool:
    reply = answer.get('in_reply_to')
    if reply and not steps_words_for(db, task_id, answer):
        return False
    if names_ticket(answer['words'], task_id):
        return True
    message_id = reply or answer.get('steps_message_id')
    if not message_id or steps_outdated(db, task_id, message_id, answer):
        return False
    if steps_given_elsewhere(db, task_id, message_id):
        return False
    if reply and recorded_steps(db, task_id, reply, answer):
        return True
    return stated_only_ask(answer) and not other_open_items(db, task_id)


def spent_by_hand_step(db: sqlite3.Connection, message_id: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM events WHERE kind=? AND json_extract(body,'$.outcome')=? "
        "AND json_extract(body,'$.answer.message_id')=?",
        (AGENT_CLOSED, HAND_STEP_DONE, message_id),
    ).fetchone()
    return row is not None


def answer_spent(db: sqlite3.Connection, task_id: str, answer: dict) -> bool:
    rows = db.execute(
        "SELECT task_id FROM events WHERE kind=? AND json_extract(body,'$.answer.message_id')=?",
        (AGENT_CLOSED, answer['message_id']),
    ).fetchall()
    used_on = {row['task_id'] for row in rows}
    return task_id in used_on or (bool(used_on) and not names_ticket(answer['words'], task_id))


def completes_a_step(question: dict, outcome: str) -> bool:
    closes = any(option['label'] == outcome and option.get('next') == 'done' for option in question['options'])
    return (question['kind'] == HAND_STEP_KIND and closes and answer_effect(question, outcome) == PROCEED
            and says_done(outcome, question['task_id']))


def tapped_step_problem(db: sqlite3.Connection, task: dict, answer: dict) -> str:
    row = db.execute("SELECT body FROM boardroom_records WHERE id=? AND kind='ask'", (answer['message_id'],)).fetchone()
    if not row or not completes_a_step(json.loads(row['body']), answer['words']):
        return 'the option he chose does not both say the step is done and close the ticket'
    return label_problem(task)


def step_answer(ask_id: str, question: dict, outcome: str, task_version: int) -> dict:
    what = question['what']
    resolution = {'owner': 'user', 'action': what, 'kind': HAND_STEP_KIND}
    return {
        'message_id': ask_id,
        'words': outcome,
        'question': what,
        'task_version': task_version,
        'blocker': {'cause': 'user_input', 'reason': what, 'resolution': resolution},
    }


def answered_step(db: sqlite3.Connection, task_id: str, answer_id: object) -> dict | None:
    if type(answer_id) is not int or not 0 < answer_id <= MAX_EVENT_ID:
        return None
    row = db.execute(
        'SELECT id,body FROM events WHERE id=? AND task_id=? AND kind=?', (answer_id, task_id, STEP_ANSWERED),
    ).fetchone()
    return {'answer_id': row['id'], **json.loads(row['body'])} if row else None


def require_standing_answer(
        db: sqlite3.Connection, task: dict, answer: dict, kevin_spoke_at: int, next_action: str
) -> None:
    key = task['id']
    require(
        answer.get('task_version') == task['version'] and answer['answer_id'] > kevin_spoke_at,
        f'That answer is older than the last change to {key} or what Kevin said on it: report what he said since',
        403,
        next_action,
    )
    require(not answer_spent(db, key, answer), 'That answer already closed a ticket and cannot close again', 403,
            next_action)


def require_hand_step_answer(db: sqlite3.Connection, task: dict, answer: dict, kevin_spoke_at: int) -> None:
    key = task['id']
    require_standing_answer(db, task, answer, kevin_spoke_at, ASK_WHICH_STEP)
    words = answer['words']
    require(
        says_done(words, key),
        "Kevin's words do not say the step is done",
        403,
        ASK_WHICH_STEP,
    )
    require(tied_to_step(db, key, answer), f'Nothing ties that answer to the step on {key}', 403, ASK_WHICH_STEP)
