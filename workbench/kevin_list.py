import json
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
from workbench.errors import require
from workbench.paused import project_is_active
from workbench.result_waits import HUMAN_OWNER, WAITING_STATUS
from workbench.review_reasons import USER_OWNERS

OFF_KEVIN_LIST = 'off_kevin_list'
WAIT_LIFTED = 'kevin_wait_lifted'
REASON_KINDS = ('answer', 'live', 'withdrawn')
OFF_LIST_SHAPE = (
    'off_kevin_list set to exactly one of: '
    '{"answer": {"message_id": "cmsg_...", "words": "<what Kevin answered, word for word>"}}; '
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
    require(
        isinstance(value, dict) and len(value) == 1 and next(iter(value)) in REASON_KINDS,
        f"{task['id']} is waiting on Kevin and this would take it off his list. Resend the same call with "
        f'{OFF_LIST_SHAPE}. To keep it on his list, leave it blocked with resolution.owner user and '
        'no new unfinished dependency or ticket in a paused project',
        403,
        f'resend with {OFF_KEVIN_LIST}',
    )
    if 'answer' in value:
        answer = only_fields(value['answer'], ('message_id', 'words'), f'{OFF_KEVIN_LIST}.answer')
        message_id = required_text(answer, 'message_id', EVIDENCE_LIMIT)
        require(MESSAGE_ID.match(message_id) is not None, 'message_id must be a project chat message id (cmsg_...)')
        return {'answer': {'message_id': message_id, 'words': required_text(answer, 'words', QUOTE_LIMIT)}}
    if 'withdrawn' in value:
        return {'withdrawn': required_text(value, 'withdrawn', QUOTE_LIMIT)}
    actor, claim_owners = owners
    proof = close_proof(value['live'], actor)
    require_live_work(db, task, proof, claim_owners)
    return {'live': proof}


def lifted_body(reason: dict, before: dict) -> str:
    return json.dumps({**reason, 'blocker': before['blocker']}, sort_keys=True)
