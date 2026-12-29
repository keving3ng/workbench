import json
import re
import sqlite3

from workbench.agent_close import (
    EVIDENCE_LIMIT,
    MESSAGE_ID,
    QUOTE_LIMIT,
    close_proof,
    only_fields,
    require_live_work,
    required_text,
)
from workbench.errors import Problem, require
from workbench.paused import project_is_active
from workbench.redaction import redact, redact_text
from workbench.result_waits import HUMAN_OWNER, WAITING_STATUS
from workbench.review_reasons import USER_OWNERS

OFF_KEVIN_LIST = 'off_kevin_list'
WAIT_LIFTED = 'kevin_wait_lifted'
REASON_KINDS = ('answer', 'live', 'withdrawn')
REFUSE_WITHOUT_REASON = False
TELEGRAM_MESSAGE_ID = re.compile(r'[1-9][0-9]{0,18}\Z')
ANSWER_LIMIT = max(QUOTE_LIMIT, 4096)
SENT_CHARS = 8000
REFUSAL_CHARS = 500
OFF_LIST_SHAPE = (
    'off_kevin_list set to exactly one of: '
    '{"answer": {"message_id": "cmsg_... or a Telegram message id", "words": "<what Kevin answered, word for word>"}}; '
    '{"live": {"commit": "<sha>", "live": "<evidence it is live>", "review": {"reviewer": "<other agent>", '
    '"verdict": "pass", "reference": "<where the review is>", "commit": "<sha>"}}}; '
    '{"withdrawn": "<why nobody needs to answer any more>"}'
)


def waits_on_kevins_list(task: dict) -> bool:
    if task['status'] == 'blocked':
        return bool(task['blocker']) and task['blocker']['resolution']['owner'] in USER_OWNERS
    if task['status'] == WAITING_STATUS:
        return (task['waiting'] or {}).get('owner') == HUMAN_OWNER
    return task['status'] == 'review' and task['review_reason'] == 'decision'


def names_paused_ticket(db: sqlite3.Connection, task: dict) -> bool:
    named = ((task['blocker'] or {}).get('resolution') or {}).get('task_id')
    row = db.execute('SELECT project_id FROM tasks WHERE id=?', (named,)).fetchone() if named else None
    return row is not None and not project_is_active(db, row['project_id'])


def left_kevins_list(db: sqlite3.Connection, before: dict, after: dict) -> bool:
    if not waits_on_kevins_list(before):
        return False
    hidden = bool(set(after['blocked_by']) - set(before['blocked_by'])) or (
        names_paused_ticket(db, after) and not names_paused_ticket(db, before)
    )
    return hidden or not waits_on_kevins_list(after)


def recorded_reason(db: sqlite3.Connection, task: dict, value: object, owners: tuple[str, list[str]]) -> dict:
    try:
        return checked_reason(db, task, value, owners)
    except Problem as refusal:
        if REFUSE_WITHOUT_REASON:
            raise
        return {'without_reason': True, **({} if value is None else refused_reason(value, refusal.message))}


def refused_reason(value: object, message: str) -> dict:
    return {
        'sent': json.dumps(redact(value), ensure_ascii=False)[:SENT_CHARS],
        'rejected': redact_text(message)[:REFUSAL_CHARS],
    }


def answer_message_id(answer: dict) -> str:
    value = answer.get('message_id')
    text = str(value) if type(value) is int else required_text(answer, 'message_id', EVIDENCE_LIMIT)
    require(
        MESSAGE_ID.match(text) is not None or TELEGRAM_MESSAGE_ID.match(text) is not None,
        'message_id must be a project chat message id (cmsg_...) or a Telegram message id',
    )
    return text


def checked_reason(db: sqlite3.Connection, task: dict, value: object, owners: tuple[str, list[str]]) -> dict:
    require(
        isinstance(value, dict) and len(value) == 1 and next(iter(value)) in REASON_KINDS,
        f"{task['id']} is waiting on Kevin and this would take it off his list. Resend the same call with "
        f'{OFF_LIST_SHAPE}. To keep it on his list, leave its status and blocker as they are '
        'and add no new unfinished dependency or ticket in a paused project',
        403,
        f'resend with {OFF_KEVIN_LIST}',
    )
    if 'answer' in value:
        answer = only_fields(value['answer'], ('message_id', 'words'), f'{OFF_KEVIN_LIST}.answer')
        message_id = answer_message_id(answer)
        return {'answer': {'message_id': message_id, 'words': required_text(answer, 'words', ANSWER_LIMIT)}}
    if 'withdrawn' in value:
        return {'withdrawn': required_text(value, 'withdrawn', QUOTE_LIMIT)}
    actor, claim_owners = owners
    proof = close_proof(value['live'], actor)
    require_live_work(db, task, proof, claim_owners)
    return {'live': proof}


def lifted_body(reason: dict, before: dict) -> str:
    return json.dumps({**reason, 'lifted_blocker': before['blocker']}, sort_keys=True)
