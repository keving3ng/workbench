"""BENCH-145: review is only for human decisions.

A task enters review with a `review_reason`:

- `decision`: Kevin must choose; the request's `reason` states the question and the options.
- `security_close`: a security-labelled ticket that the human closes.
- `proposal_review`: the ticket's document is in review. An investigation (research or proposal work, or a planned
  ticket titled "Investigate:") does not wait in review for it: it completes, and the document's own review stays
  Kevin's gate.

Every other piece of finished or waiting work has another exit, named in REVIEW_EXITS. This module reads the database
but never imports the store, so the rules stay in one place.
"""
import re
import sqlite3
from dataclasses import dataclass

from workbench.errors import Problem, require
from workbench.verified_done import HUMAN_ONLY_LABELS

HUMAN_ACTOR = 'human'  # the web UI's actor, as workbench.store names it; this module cannot import the store
DECISION = 'decision'
SECURITY_CLOSE = 'security_close'
PROPOSAL_REVIEW = 'proposal_review'
REVIEW_REASONS = (DECISION, SECURITY_CLOSE, PROPOSAL_REVIEW)
SECURITY_LABEL = 'security'
INVESTIGATE_PREFIX = 'investigate:'
PROPOSAL_WORK_TYPES = ('research', 'proposal')
CLOSING_DOCUMENT_STATES = ('in_review', 'approved')
CLOSING_DOCUMENT_KINDS = ('proposal', 'research', 'decision')
REVIEW_LIMIT = 5
STALE_SUBMITTER_SECONDS = 24 * 3600
UNKNOWN_SUBMITTERS = ('', 'unknown')
TASK_ID = re.compile(r'(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*-\d+\b')
USER_OWNERS = ('user', 'shared')
REVIEW_EXITS = (
    'Choose the exit that fits: '
    '(1) merged but not live yet: stay in_progress, or status blocked with a blocker whose cause is dependency and '
    'resolution owner is agent; '
    '(2) needs Kevin\'s hands: status blocked with resolution owner user and a step-by-step user_action (exact '
    'commands and click paths); '
    '(3) finished: status done with a result holding the Proof; '
    '(4) a human decision: status review with review_reason decision (put the question and options in reason), '
    'security_close (security-labelled tickets) or proposal_review (the ticket\'s document is submitted).'
)


@dataclass(frozen=True)
class TaskChange:
    """One update_task request: the stored task, the merged values being written, and the request body."""
    old: dict
    values: dict
    data: dict


def review_reason_input(data: dict) -> str | None:
    """The requested review_reason, or None when the request does not name one."""
    reason = data.get('review_reason')
    if reason is None:
        return None
    require(
        reason in REVIEW_REASONS,
        'review_reason must be decision, security_close or proposal_review. ' + REVIEW_EXITS,
    )
    return reason


def refuse_reasonless_submission(problems: list[str]) -> Problem:
    """A submission without review_reason that the server could not verify for done."""
    return Problem(
        400,
        'Review is only for human decisions, so this submission needs a review_reason. It could not complete on its '
        'own because: ' + '; '.join(problems) + '. ' + REVIEW_EXITS,
        'review_reason_required',
        {'problems': problems},
    )


def is_security_ticket(task: dict) -> bool:
    return SECURITY_LABEL in {label.lower() for label in task['labels']}


def is_investigation(task: dict) -> bool:
    """Research or proposal work, or a planned ticket titled "Investigate:"."""
    if task['work_type'] in PROPOSAL_WORK_TYPES:
        return True
    return task['work_type'] == 'planned' and task['title'].strip().lower().startswith(INVESTIGATE_PREFIX)


def held_labels(task: dict) -> list[str]:
    """The stored labels that keep a ticket with a human (security, human-step, decision, ...)."""
    return sorted({label.lower() for label in task['labels']} & HUMAN_ONLY_LABELS)


def require_reason_fits(task: dict, reason: str, question: str) -> None:
    """Each reason applies only to the work it names; a security ticket waits only as security_close."""
    require(
        reason == SECURITY_CLOSE or not is_security_ticket(task),
        'A security-labelled ticket waits in review only with review_reason security_close',
    )
    if reason == DECISION:
        require(
            bool(question.strip()),
            'review_reason decision needs reason: the question Kevin must answer and the options',
        )
        return
    if reason == SECURITY_CLOSE:
        require(
            is_security_ticket(task),
            'review_reason security_close is only for tickets labelled security. ' + REVIEW_EXITS,
        )
        return
    require(
        is_investigation(task),
        'review_reason proposal_review is for research or proposal tickets, or planned tickets titled '
        '"Investigate:". ' + REVIEW_EXITS,
    )


def proposal_close_problems(db: sqlite3.Connection, task: dict) -> list[str]:
    """Why an investigation cannot complete on its submitted document (empty when it can)."""
    problems = []
    if not is_investigation(task):
        problems.append('only research or proposal tickets, or planned "Investigate:" tickets, close on a document')
    held = held_labels(task)
    if held:
        problems.append(f"label {', '.join(held)} keeps this ticket with a human (security: review_reason "
                        'security_close)')
    states = ','.join('?' * len(CLOSING_DOCUMENT_STATES))
    kinds = ','.join('?' * len(CLOSING_DOCUMENT_KINDS))
    if not db.execute(
        f'SELECT 1 FROM documents WHERE task_id=? AND status IN ({states}) AND kind IN ({kinds})',
        (task['id'], *CLOSING_DOCUMENT_STATES, *CLOSING_DOCUMENT_KINDS),
    ).fetchone():
        problems.append(
            'no linked proposal, research or decision document is submitted or approved; save one with this task_id '
            'and call submit_document first'
        )
    if db.execute(
        "SELECT 1 FROM documents WHERE task_id=? AND status='draft' AND kind IN ('proposal','research','decision')",
        (task['id'],),
    ).fetchone():
        problems.append('a linked proposal, research or decision document is still a draft; submit it first')
    if db.execute(
        "SELECT 1 FROM tasks WHERE parent_id=? AND status NOT IN ('done','cancelled')", (task['id'],)
    ).fetchone():
        problems.append('open subtickets remain')
    if task['blocked_by']:
        problems.append('unfinished dependencies remain')
    return problems


def submitter_is_stale(db: sqlite3.Connection, submitter: str, now: float) -> bool:
    """True when the agent that submitted a task for review is unknown or has done nothing in Workbench for 24h."""
    if submitter == HUMAN_ACTOR:
        return False
    if submitter in UNKNOWN_SUBMITTERS:
        return True
    last_event = db.execute('SELECT max(created_at) FROM events WHERE actor=?', (submitter,)).fetchone()[0]
    last_update = db.execute('SELECT max(updated_at) FROM tasks WHERE updated_by=?', (submitter,)).fetchone()[0]
    last_activity = max(last_event or 0, last_update or 0)
    return last_activity < now - STALE_SUBMITTER_SECONDS


def superseding_task_problem(db: sqlite3.Connection, task: dict, reason: str) -> str:
    """Why a superseded cancellation is refused ('' when cancellation.reason names a live superseding task in the same
    project)."""
    named = [found for found in TASK_ID.findall(reason or '') if found != task['id']]
    if not named:
        return 'cancellation.reason must name the superseding ticket id (for example BENCH-12), other than this one'
    for task_id in named:
        row = db.execute('SELECT status,project_id FROM tasks WHERE id=?', (task_id,)).fetchone()
        if row is not None and row['status'] != 'cancelled' and row['project_id'] == task['project_id']:
            return ''
    return f"the superseding ticket {', '.join(named)} does not exist, is cancelled or is in another project"


def review_load(db: sqlite3.Connection) -> dict:
    """Tasks waiting in review across every project, with a warning past the limit."""
    count = db.execute("SELECT count(*) FROM tasks WHERE status='review'").fetchone()[0]
    warning = None
    if count > REVIEW_LIMIT:
        warning = (
            f'{count} tickets are in review across projects (limit {REVIEW_LIMIT}). Review is only for decisions, '
            'security closes and proposals; the oldest are listed first.'
        )
    return {'count': count, 'limit': REVIEW_LIMIT, 'warning': warning}


def action_item(task: dict) -> dict:
    """One entry of the "Your actions" lane: a blocked task waiting on Kevin's hands."""
    resolution = task['blocker']['resolution']
    return {
        'id': task['id'],
        'project_id': task['project_id'],
        'title': task['title'],
        'priority': task['priority'],
        'version': task['version'],
        'updated_at': task['updated_at'],
        'owner': resolution['owner'],
        'reason': task['blocker']['reason'],
        'user_action': resolution['user_action'] or resolution['action'],
        'url': resolution['url'],
    }
