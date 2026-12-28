import json
import re
import sqlite3
import time

from workbench.blockers import COMMIT_PATTERN
from workbench.errors import require, require_choice, require_current_version, string
from workbench.review_reasons import HUMAN_ACTOR
from workbench.statuses import TERMINAL

CLOSER_AGENTS = frozenset({'claude-mac'})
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


def close_proof(proof: object, actor: str) -> dict:
    proof = only_fields(proof, ('commit', 'live', 'review'), 'proof')
    review = only_fields(proof.get('review'), ('reviewer', 'verdict', 'reference', 'commit'), 'proof.review')
    commit = commit_of(proof)
    require(same_commit(commit, commit_of(review)), 'proof.review.commit must be the commit being closed')
    require(review.get('verdict') == 'pass', "proof.review.verdict must be 'pass'")
    reviewer = required_text(review, 'reviewer', EVIDENCE_LIMIT)
    require(reviewer.casefold() != actor.casefold(), 'The reviewer must not be the agent closing the ticket')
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


def recorded_live(db: sqlite3.Connection, task: dict, commit: str) -> bool:
    for row in db.execute(
        'SELECT covers,removed FROM live_releases WHERE project_id=? AND voided_at IS NULL ORDER BY id DESC',
        (task['project_id'],),
    ):
        if any(same_commit(commit, item) for item in json.loads(row['removed'])):
            return False
        if any(same_commit(commit, item) for item in json.loads(row['covers'])):
            return True
    delivery = db.execute(
        "SELECT body FROM events WHERE task_id=? AND kind='task_delivered' ORDER BY id DESC LIMIT 1", (task['id'],),
    ).fetchone()
    if delivery is None:
        return False
    receipt = json.loads(delivery['body'])
    return (
        receipt.get('health_status') == 'healthy'
        and receipt.get('default_branch') is True
        and same_commit(commit, str(receipt.get('commit_sha')))
    )


def kevin_reopened_at(db: sqlite3.Connection, task_id: str) -> int:
    row = db.execute(
        "SELECT max(e.id) FROM events e WHERE e.task_id=? AND e.actor=? AND (e.kind='review_decided' "
        "OR (e.kind='updated' AND json_valid(e.body) AND json_type(e.body,'$.status') IS NOT NULL)) "
        'AND EXISTS (SELECT 1 FROM events c WHERE c.task_id=e.task_id AND c.kind=? AND c.id<e.id)',
        (task_id, HUMAN_ACTOR, AGENT_CLOSED),
    ).fetchone()
    return row[0] or 0


def reported_answer(db: sqlite3.Connection, task_id: str, answer_id: object) -> dict:
    require(type(answer_id) is int, 'answer_id must be the id report_answer returned')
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

    def agent_close(self, key: str, data: dict, actor: str, verified_agent: str | None) -> dict:
        require_closer(actor, verified_agent)
        data = only_fields(data, ('version', 'outcome', 'proof', 'answer_id'), 'agent close')
        outcome = data.get('outcome')
        require_choice(outcome, CLOSE_OUTCOMES, 'outcome')
        with self.transaction() as db:
            task = self.task(db, key)
            self._require_closable(db, task, data.get('version'), actor)
            record = self._close_record(db, task, outcome, data, actor)
            self._write_close(db, task, outcome, record, actor)
            return self.task(db, task['id'])

    def _require_closable(self, db: sqlite3.Connection, task: dict, version: object, actor: str) -> None:
        key = task['id']
        require(type(version) is int, 'version must be an integer')
        require_current_version(version, task['version'])
        require(task['status'] not in TERMINAL, f"{key} is already {task['status']}", 409)
        require(
            not task['claim_active'] or task['claim_owner'] == actor,
            f"{task['claim_owner']} holds an active claim on {key}",
            409,
        )
        self.refuse_while_question_open(db, key)
        require(not self.gating_children(db, task), 'Finish or cancel all subtickets before closing the parent', 409)

    def _close_record(
        self, db: sqlite3.Connection, task: dict, outcome: str, data: dict, actor: str
    ) -> dict:
        key = task['id']
        reopened = kevin_reopened_at(db, key)
        answer = None
        if data.get('answer_id') is not None:
            answer = reported_answer(db, key, data['answer_id'])
        require(
            not reopened or bool(answer and answer['answer_id'] > reopened),
            f'Kevin reopened {key} after an agent closed it: closing again needs an answer reported since then',
            403,
        )
        if outcome == 'wont_do':
            require(answer is not None, "Closing as won't do needs answer_id: report Kevin's answer first")
            require(data.get('proof') is None, "Won't do takes no proof")
            return {'outcome': outcome, 'answer': answer}
        require(task['work_type'] in PROOF_WORK_TYPES, 'Research and proposal tickets close on their documents', 409)
        require(not task['blocked_by'], 'Unfinished dependencies block this transition', 409)
        require(not self.unreviewed_documents(db, key), 'Finish document reviews before completing this task', 409)
        proof = close_proof(data.get('proof'), actor)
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
    ) -> None:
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

    def agent_closes(self, days: int = DEFAULT_LIST_DAYS) -> dict:
        require(0 < days <= MAX_LIST_DAYS, f'days must be from 1 to {MAX_LIST_DAYS}')
        with self.connect() as db:
            rows = db.execute(
                'SELECT e.id,e.kind,e.actor,e.body,e.created_at,t.id AS task_id,t.title,t.project_id,t.status '
                'FROM events e JOIN tasks t ON t.id=e.task_id WHERE e.kind IN (?,?) AND e.created_at>=? '
                'ORDER BY e.id DESC LIMIT ?',
                (AGENT_CLOSED, ANSWER_REPORTED, time.time() - days * SECONDS_PER_DAY, LIST_LIMIT),
            ).fetchall()
        items = [{**dict(row), 'body': json.loads(row['body'])} for row in rows]
        return {'items': items, 'count': len(items)}
