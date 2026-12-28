import json
import re
import sqlite3
import time

from workbench.blockers import COMMIT_PATTERN
from workbench.boardroom import task_decisions
from workbench.errors import require, require_choice, require_current_version, string
from workbench.result_waits import RESULTS_DUE, WAITING_STATUS
from workbench.review_reasons import HUMAN_ACTOR, USER_OWNERS, is_investigation
from workbench.statuses import TERMINAL
from workbench.verified_done import HOLD_LABELS, label_keys

CLOSER_AGENTS = frozenset({'claude-mac'})
CLOSER_NEXT_ACTION = 'keep it in progress or blocked until live and reviewed, then close it with agent_close'
ANSWER_REPORTED = 'answer_reported'
AGENT_CLOSED = 'agent_closed'
CLOSE_OUTCOMES = ('done', 'wont_do')
PROOF_WORK_TYPES = ('planned', 'experimental')
MESSAGE_ID = re.compile(r'cmsg_[A-Za-z0-9]{10,80}\Z')
QUOTE_LIMIT = 2000
EVIDENCE_LIMIT = 500
DEFAULT_LIST_DAYS = 14
MAX_LIST_DAYS = 90
LIST_LIMIT = 200
MAX_EVENT_ID = 2**63 - 1
AGENT_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{1,63}\Z')
COMMIT_IN_TEXT = re.compile(r'\b[0-9a-f]{7,40}\b')
SECONDS_PER_DAY = 86400


def require_closer(actor: str, verified_agent: str | None) -> None:
    require(
        verified_agent is not None and verified_agent == actor and actor in CLOSER_AGENTS,
        f"Only the {', '.join(sorted(CLOSER_AGENTS))} token can report Kevin's answers or close tickets this way",
        403,
        'leave the ticket, and ask the Mac coordinator or Kevin',
    )


def only_fields(data: object, allowed: tuple[str, ...], name: str) -> dict:
    require(isinstance(data, dict), f'{name} must be a JSON object')
    unknown = sorted(set(data) - set(allowed))
    require(not unknown, f"Unknown {name} fields: {', '.join(unknown)}. Accepted: {', '.join(allowed)}")
    return data


def required_text(data: dict, key: str, limit: int) -> str:
    text = string(data, key, required=True, limit=limit).strip()
    require(bool(text), f'{key} is required')
    return text


def commit_of(data: dict) -> str:
    commit = required_text(data, 'commit', EVIDENCE_LIMIT)
    require(COMMIT_PATTERN.match(commit) is not None, 'commit must be 7 to 40 lowercase hex characters')
    return commit


def same_commit(left: str, right: str) -> bool:
    return left.startswith(right) or right.startswith(left)


def agent_key(name: str) -> str:
    return name.casefold().replace('_', '-')


def close_proof(proof: object, actor: str) -> dict:
    proof = only_fields(proof, ('commit', 'live', 'review'), 'proof')
    review = only_fields(proof.get('review'), ('reviewer', 'verdict', 'reference', 'commit'), 'proof.review')
    commit = commit_of(proof)
    require(same_commit(commit, commit_of(review)), 'proof.review.commit must be the commit being closed')
    require(review.get('verdict') == 'pass', "proof.review.verdict must be 'pass'")
    reviewer = required_text(review, 'reviewer', EVIDENCE_LIMIT)
    require(AGENT_NAME.match(reviewer) is not None, "reviewer must be a plain agent name such as 'opus-review'")
    require(agent_key(reviewer) != agent_key(actor), 'The reviewer must not be the agent closing the ticket')
    return {
        'commit': commit,
        'live': required_text(proof, 'live', EVIDENCE_LIMIT),
        'review': {
            'reviewer': reviewer,
            'verdict': 'pass',
            'reference': required_text(review, 'reference', EVIDENCE_LIMIT),
            'commit': review['commit'],
        },
    }


def delivery_receipts(db: sqlite3.Connection, task_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT body FROM events WHERE task_id=? AND kind='task_delivered' ORDER BY id DESC", (task_id,),
    ).fetchall()
    return [json.loads(row['body']) for row in rows]


def ticket_names_commit(db: sqlite3.Connection, task: dict, commit: str) -> bool:
    named = [str(item.get('commit_sha')) for item in delivery_receipts(db, task['id'])]
    named = [item for item in named if COMMIT_PATTERN.match(item)] + COMMIT_IN_TEXT.findall(task['result'])
    return any(same_commit(commit, item) for item in named)


def recorded_live(db: sqlite3.Connection, task: dict, commit: str) -> bool:
    for row in db.execute(
        'SELECT covers,removed FROM live_releases WHERE project_id=? AND voided_at IS NULL ORDER BY id DESC',
        (task['project_id'],),
    ):
        if any(same_commit(commit, item) for item in json.loads(row['removed'])):
            return False
        if any(same_commit(commit, item) for item in json.loads(row['covers'])):
            return True
    receipts = delivery_receipts(db, task['id'])
    latest = receipts[0] if receipts else {}
    return (
        latest.get('health_status') == 'healthy'
        and latest.get('default_branch') is True
        and COMMIT_PATTERN.match(str(latest.get('commit_sha'))) is not None
        and same_commit(commit, latest['commit_sha'])
    )


def sent_back_at(db: sqlite3.Connection, task_id: str) -> int:
    row = db.execute(
        "SELECT max(e.id) FROM events e WHERE e.task_id=? AND e.actor=? AND ("
        "e.kind IN ('document_reject','document_request_changes','review_withdrawn') "
        "OR (e.kind='review_decided' AND json_extract(e.body,'$.to')!='done') "
        "OR (e.kind='updated' AND json_valid(e.body) AND json_type(e.body,'$.status') IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM events c WHERE c.task_id=e.task_id AND c.id<e.id AND (c.kind IN (?,'auto_done') "
        "OR (c.kind='review_decided' AND json_extract(c.body,'$.to')='done') OR (c.kind='updated' "
        "AND json_valid(c.body) AND json_extract(c.body,'$.status') IN ('done','cancelled'))))))",
        (task_id, HUMAN_ACTOR, AGENT_CLOSED),
    ).fetchone()
    return row[0] or 0


def moved_by_kevin_at(db: sqlite3.Connection, task_id: str, condition: str) -> int:
    row = db.execute(
        "SELECT max(id) FROM events WHERE task_id=? AND actor=? AND json_valid(body) "
        "AND coalesce(json_extract(body,'$.reason'),'') NOT IN ('project paused','project resumed') "
        f"AND ({condition})",
        (task_id, HUMAN_ACTOR),
    ).fetchone()
    return row[0] or 0


def lifted_at(db: sqlite3.Connection, task_id: str) -> int:
    return moved_by_kevin_at(
        db, task_id,
        "kind='review_decided' OR (kind IN ('updated','release') "
        f"AND json_extract(body,'$.status') NOT IN ('blocked','{WAITING_STATUS}'))",
    )


def kevin_block_at(db: sqlite3.Connection, task_id: str) -> int:
    blocked = moved_by_kevin_at(
        db, task_id,
        "kind IN ('created','updated','release') "
        f"AND (json_extract(body,'$.status') IN ('blocked','{WAITING_STATUS}') "
        "OR json_type(body,'$.blocker')='object')",
    )
    due = db.execute(
        "SELECT max(id) FROM events WHERE task_id=? AND kind=? AND json_extract(body,'$.owner')=? "
        "AND json_extract(body,'$.to')='blocked'",
        (task_id, RESULTS_DUE, HUMAN_ACTOR),
    ).fetchone()[0] or 0
    asked = max(blocked, due)
    return asked if asked > lifted_at(db, task_id) else 0


def held_at(db: sqlite3.Connection, task_id: str) -> int:
    rows = db.execute(
        "SELECT id,json_extract(body,'$.labels') AS labels FROM events WHERE task_id=? AND json_valid(body) "
        "AND json_type(body,'$.labels')='array' ORDER BY id DESC",
        (task_id,),
    )
    for row in rows:
        if label_keys(json.loads(row['labels'])) & HOLD_LABELS:
            return row['id']
    latest = db.execute('SELECT max(id) FROM events WHERE task_id=? AND kind!=?', (task_id, ANSWER_REPORTED))
    return latest.fetchone()[0] or 0


def kevin_said_at(db: sqlite3.Connection, task_id: str) -> int:
    lifted = lifted_at(db, task_id)
    owners = ','.join('?' * len(USER_OWNERS))
    parked = db.execute(
        "SELECT 1 FROM events WHERE task_id=? AND id>? AND actor!=? AND json_valid(body) "
        f"AND json_extract(body,'$.blocker.resolution.owner') IN ({owners})",
        (task_id, lifted, HUMAN_ACTOR, *USER_OWNERS),
    ).fetchone()
    if parked is None:
        return 0
    commented = db.execute(
        "SELECT max(id) FROM events WHERE task_id=? AND id>? AND actor=? AND kind='comment' "
        "AND body NOT LIKE 'Kevin decided:%' AND body NOT LIKE 'Kevin: done%'",
        (task_id, lifted, HUMAN_ACTOR),
    ).fetchone()[0] or 0
    decisions = task_decisions(db, task_id)
    if not decisions or decisions[-1]['closes']:
        return commented
    decided = db.execute('SELECT max(id) FROM events WHERE created_at<=?', (decisions[-1]['created_at'],)).fetchone()[0]
    return max(commented, decided if decided >= lifted else 0)


def unanswered_wait_at(db: sqlite3.Connection, task_id: str, parked_counts: bool) -> int:
    asks = ["json_extract(body,'$.review_reason')='decision'",
            "(kind='updated' AND json_extract(body,'$.question') IS NOT NULL)"]
    values = []
    if parked_counts:
        asks.append(f"json_extract(body,'$.blocker.resolution.owner') IN ({','.join('?' * len(USER_OWNERS))})")
        values += USER_OWNERS
    asked = db.execute(
        f"SELECT max(id) FROM events WHERE task_id=? AND json_valid(body) AND ({' OR '.join(asks)})",
        (task_id, *values),
    ).fetchone()[0]
    return asked if asked is not None and asked > lifted_at(db, task_id) else 0


def waits_on_kevin(task: dict, parked_counts: bool) -> bool:
    if task['status'] == 'review':
        return task['review_reason'] == 'decision'
    if task['status'] == WAITING_STATUS:
        return (task['waiting'] or {'owner': HUMAN_ACTOR})['owner'] == HUMAN_ACTOR
    blocker = task['blocker'] if parked_counts and task['status'] == 'blocked' else None
    return bool(blocker) and blocker['resolution']['owner'] in USER_OWNERS


def reported_answer(db: sqlite3.Connection, task_id: str, answer_id: object) -> dict:
    require(type(answer_id) is int and 0 < answer_id <= MAX_EVENT_ID,
            'answer_id must be the id report_answer returned')
    row = db.execute(
        'SELECT id,body FROM events WHERE id=? AND task_id=? AND kind=?', (answer_id, task_id, ANSWER_REPORTED),
    ).fetchone()
    require(row is not None, f'No reported answer {answer_id} on {task_id}', 404)
    return {'answer_id': row['id'], **json.loads(row['body'])}


def close_summary(outcome: str, record: dict) -> str:
    if outcome == 'done':
        review = record['proof']['review']
        return (
            f"## Closed by agent\n- commit: {record['proof']['commit']}\n- live: {record['proof']['live']}\n"
            f"- review: pass by {review['reviewer']}, {review['reference']}"
        )
    answer = record['answer']
    return (
        f"## Closed by agent\n- won't do, on Kevin's answer as reported by an agent ({answer['message_id']})\n"
        f"- asked: {answer['question']}\n- answered: {answer['words']}"
    )


class AgentCloses:
    def report_answer(self, key: str, data: dict, actor: str, verified_agent: str | None) -> dict:
        require_closer(actor, verified_agent)
        data = only_fields(data, ('message_id', 'words', 'question'), 'reported answer')
        message_id = required_text(data, 'message_id', EVIDENCE_LIMIT)
        require(MESSAGE_ID.match(message_id) is not None, 'message_id must be a project chat message id (cmsg_...)')
        body = {
            'message_id': message_id,
            'words': required_text(data, 'words', QUOTE_LIMIT),
            'question': required_text(data, 'question', QUOTE_LIMIT),
        }
        with self.transaction() as db:
            task = self.task(db, key)
            answer_id = self.event(
                db, task['id'], task['project_id'], ANSWER_REPORTED, actor, json.dumps(body, sort_keys=True),
            )
        return {'answer_id': answer_id, 'task_id': task['id'], 'reported_by': actor, **body}

    def agent_close(
        self, key: str, data: dict, actor: str, verified_agent: str | None, token: str = ''
    ) -> dict:
        require_closer(actor, verified_agent)
        data = only_fields(data, ('version', 'outcome', 'proof', 'answer_id'), 'agent close')
        outcome = data.get('outcome')
        require_choice(outcome, CLOSE_OUTCOMES, 'outcome')
        with self.transaction() as db:
            task = self.task(db, key)
            self._require_closable(db, task, data.get('version'), actor, token)
            record = self._close_record(db, task, outcome, data, actor)
            warning = self._write_close(db, task, outcome, record, actor)
            closed = self.task(db, task['id'])
        return {**closed, 'warnings': [warning]} if warning else closed

    def _require_closable(
        self, db: sqlite3.Connection, task: dict, version: object, actor: str, token: str
    ) -> None:
        key = task['id']
        require(type(version) is int, 'version must be an integer')
        require_current_version(version, task['version'])
        require(task['status'] not in TERMINAL, f"{key} is already {task['status']}", 409)
        if task['claim_active']:
            self.guard_claim(db, key, actor, token, required=True)
        self.refuse_while_question_open(db, key)
        require(not self.gating_children(db, task), 'Finish or cancel all subtickets before closing the parent', 409)

    def _close_record(
        self, db: sqlite3.Connection, task: dict, outcome: str, data: dict, actor: str
    ) -> dict:
        key = task['id']
        held = bool(label_keys(task['labels']) & HOLD_LABELS)
        said = kevin_said_at(db, key)
        parked_counts = held or said > 0 or outcome != 'done'
        since = max(said, sent_back_at(db, key), kevin_block_at(db, key), unanswered_wait_at(db, key, parked_counts))
        if held:
            since = max(since, held_at(db, key))
        answer = None
        if data.get('answer_id') is not None:
            answer = reported_answer(db, key, data['answer_id'])
        require(
            not (since or held or waits_on_kevin(task, parked_counts)) or bool(answer and answer['answer_id'] > since),
            f'{key} waits on Kevin or he sent it back: report_answer with what he said since, then close with its '
            'answer_id',
            403,
        )
        if outcome == 'wont_do':
            require(answer is not None, "Closing as won't do needs answer_id: report Kevin's answer first")
            require(data.get('proof') is None, "Won't do takes no proof")
            return {'outcome': outcome, 'answer': answer}
        require(
            task['work_type'] in PROOF_WORK_TYPES and not is_investigation(task),
            'Research, proposal and Investigate: tickets close on their documents',
            409,
        )
        require(not task['blocked_by'], 'Unfinished dependencies block this transition', 409)
        require(not self.unreviewed_documents(db, key), 'Finish document reviews before completing this task', 409)
        proof = close_proof(data.get('proof'), actor)
        owners = {agent_key(owner or '') for owner in self.claim_owners(db, key, task['claim_owner'])}
        require(
            agent_key(proof['review']['reviewer']) not in owners,
            f'The reviewer must not have claimed {key}: review by the agent that did the work does not count',
        )
        require(
            ticket_names_commit(db, task, proof['commit']),
            f"Nothing on {key} names {proof['commit']}: record_delivery or put the commit in its result first",
            409,
        )
        require(
            recorded_live(db, task, proof['commit']),
            f"No live release of {task['project_id']} or healthy default-branch delivery on {key} records "
            f"{proof['commit']}",
            409,
            'record_delivery once the commit is live and healthy, then retry',
        )
        return {'outcome': outcome, 'proof': proof, **({'answer': answer} if answer else {})}

    def _write_close(
        self, db: sqlite3.Connection, task: dict, outcome: str, record: dict, actor: str
    ) -> str:
        key, now = task['id'], time.time()
        status = 'done' if outcome == 'done' else 'cancelled'
        result = '\n\n'.join(part for part in (task['result'], close_summary(outcome, record)) if part)
        cancellation = None
        if status == 'cancelled':
            cancellation = {'resolution': 'wont_do', 'reason': f"Kevin, as reported: {record['answer']['words']}"}
        db.execute(
            'UPDATE tasks SET status=?,result=?,blocker=NULL,waiting=NULL,review_reason=NULL,review_question=NULL,'
            'cancellation=?,completed_at=?,claim_token=NULL,claim_until=NULL,version=version+1,updated_at=?,'
            'updated_by=? WHERE id=?',
            (status, result, json.dumps(cancellation) if cancellation else None,
             now if status == 'done' else None, now, actor, key),
        )
        self.event(db, key, task['project_id'], 'updated', actor, json.dumps({'status': status, 'result': result}))
        self.event(db, key, task['project_id'], AGENT_CLOSED, actor, json.dumps(record, sort_keys=True))
        self.reindex_task(db, key, now)
        self.reroute_held_dependants(db, key, actor, cancellation)
        self.release_dependants(db, key, actor)
        return self.cancelled_dependants_warning(db, key) if status == 'cancelled' else ''

    def agent_closes(self, days: int = DEFAULT_LIST_DAYS) -> dict:
        require(0 < days <= MAX_LIST_DAYS, f'days must be from 1 to {MAX_LIST_DAYS}')
        items, truncated = [], False
        with self.connect() as db:
            for kind in (AGENT_CLOSED, ANSWER_REPORTED):
                rows = db.execute(
                    'SELECT e.id,e.kind,e.actor,e.body,e.created_at,t.id AS task_id,t.title,t.project_id,t.status '
                    'FROM events e JOIN tasks t ON t.id=e.task_id WHERE e.kind=? AND e.created_at>=? '
                    'ORDER BY e.id DESC LIMIT ?',
                    (kind, time.time() - days * SECONDS_PER_DAY, LIST_LIMIT + 1),
                ).fetchall()
                truncated = truncated or len(rows) > LIST_LIMIT
                items += [{**dict(row), 'body': json.loads(row['body'])} for row in rows[:LIST_LIMIT]]
        items.sort(key=lambda item: item['id'], reverse=True)
        return {'items': items, 'count': len(items), 'truncated': truncated}
