import re
import sqlite3

from workbench.blockers import QUESTION_EFFECTS
from workbench.statuses import AGENT_CLOSED, HUMAN_ACTOR

SENT_BACK_PROBLEM = 'Kevin sent this ticket back, so only his approval closes it'
SENT_BACK_NEXT_ACTION = (
    'submit_for_review with review_reason decision (security_close for a security ticket) and ask Kevin to approve it'
)

CHANGES_DECIDED = 'changes_decided'
PROCEED, REFUSE = QUESTION_EFFECTS
NAMED_APPROVAL = r'((ship|merge|release|deploy|close) (it|this)|no changes?( needed)?)'
CLEARLY_APPROVES = re.compile(
    rf'((yes|ok|okay)[ ,.;:!]+)?{NAMED_APPROVAL}([ ,.;:!]+{NAMED_APPROVAL})*[ .!]*', re.IGNORECASE
)
PLAIN_YES = re.compile(r'(yes|yeah|ok|okay)( \(recommended\))?[ .!]*', re.IGNORECASE)
SHIPS = r'(ship|merge|release|deploy)( and (ship|merge|release|deploy))?'
CHANGE = r'( (it|this|that|(the|this|that) (change|fix|update|version)))?'
TICKET = r'( (it|this|that|(the|this|that) ticket))?'
ASKS_FOR_THE_STEP = re.compile(
    rf'((shall|should|can|may) (i|we) |ok(ay)? to )?'
    rf'({SHIPS}{CHANGE}|merge (the|this|that) branch|close{TICKET}|{SHIPS} and close( (it|this|that))?)'
    rf'( now| today)?\?',
    re.IGNORECASE,
)


def holds_ticket(decision: dict) -> bool:
    if decision['closes']:
        return False
    return not CLEARLY_APPROVES.fullmatch(re.sub(r'[\s_-]+', ' ', decision['outcome']).strip())


def says_yes_to_the_step(question: str, outcome: str) -> bool:
    return bool(PLAIN_YES.fullmatch(outcome.strip()) and ASKS_FOR_THE_STEP.fullmatch(question.strip()))


def answer_approves(answer: dict) -> bool:
    effect = answer.get('effect')
    if effect == REFUSE:
        return False
    if effect == PROCEED and says_yes_to_the_step(answer['what'], answer['outcome']):
        return True
    return not holds_ticket({**answer, 'closes': False})


def sent_back_at(db: sqlite3.Connection, task_id: str) -> int:
    row = db.execute(
        "SELECT max(e.id) FROM events e WHERE e.task_id=? AND (e.kind=? OR e.actor=? AND ("
        "e.kind IN ('document_reject','document_request_changes','review_withdrawn') "
        "OR (e.kind='review_decided' AND json_extract(e.body,'$.to')!='done') "
        "OR (e.kind='updated' AND json_valid(e.body) AND json_type(e.body,'$.status') IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM events c WHERE c.task_id=e.task_id AND c.id<e.id AND (c.kind IN (?,'auto_done') "
        "OR (c.kind='review_decided' AND json_extract(c.body,'$.to')='done') OR (c.kind IN ('updated','created') "
        "AND json_valid(c.body) AND json_extract(c.body,'$.status') IN ('done','cancelled')))))))",
        (task_id, CHANGES_DECIDED, HUMAN_ACTOR, AGENT_CLOSED),
    ).fetchone()
    return row[0] or 0


def cleared_at(db: sqlite3.Connection, task_id: str) -> int:
    row = db.execute(
        "SELECT max(id) FROM events WHERE task_id=? AND (kind=? OR (actor=? AND json_valid(body) AND "
        "((kind='review_decided' AND json_extract(body,'$.to')='done') "
        "OR (kind='updated' AND json_extract(body,'$.status')='done'))))",
        (task_id, AGENT_CLOSED, HUMAN_ACTOR),
    ).fetchone()
    return row[0] or 0


def still_sent_back(db: sqlite3.Connection, task_id: str) -> bool:
    return sent_back_at(db, task_id) > cleared_at(db, task_id)
