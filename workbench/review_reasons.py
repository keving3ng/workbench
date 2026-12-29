import re
import sqlite3
from dataclasses import dataclass

from workbench.errors import Problem, require
from workbench.sent_back import SENT_BACK_PROBLEM, still_sent_back
from workbench.statuses import HUMAN_ACTOR
from workbench.verified_done import HUMAN_ONLY_LABELS, human_hold_labels, label_keys, security_marked

DECISION = 'decision'
DECISION_PENDING_PROBLEM = (
    "This ticket is in review for Kevin's decision and his answer is not recorded: only his answer finishes it"
)
SECURITY_CLOSE = 'security_close'
PROPOSAL_REVIEW = 'proposal_review'
REVIEW_REASONS = (DECISION, SECURITY_CLOSE, PROPOSAL_REVIEW)
SECURITY_LABEL = 'security'
INVESTIGATE_PREFIX = 'investigate:'
PROPOSAL_WORK_TYPES = ('research', 'proposal')
CLOSING_DOCUMENT_STATES = ('in_review', 'approved', 'published')
CLOSING_DOCUMENT_KINDS = ('proposal', 'research', 'decision')
ROUTINE_DOCUMENT_KINDS = ('proposal', 'research')
REVIEW_LIMIT = 5
STALE_SUBMITTER_SECONDS = 24 * 3600
UNKNOWN_SUBMITTERS = ('', 'unknown')
DRAFTS_IN_QUESTION_SQL = (
    "FROM documents d JOIN tasks t ON t.id=d.task_id LEFT JOIN document_reviews r ON r.id="
    "(SELECT max(id) FROM document_reviews WHERE document_id=d.id) "
    "WHERE d.status='draft' AND t.status='review' AND t.review_reason IN ('decision','proposal_review') "
)
SUPERSEDED_SUBMISSIONS_SQL = (
    f"SELECT d.id,r.revision {DRAFTS_IN_QUESTION_SQL} AND r.action='submit' AND NOT EXISTS ("
    "SELECT 1 FROM events w WHERE w.task_id=t.id AND w.kind='document_revised' AND CASE WHEN json_valid(w.body) THEN "
    "json_extract(w.body,'$.document_id')=d.id AND json_extract(w.body,'$.revision')=r.revision+1 "
    "AND json_extract(w.body,'$.revised_from')!='in_review' END)"
)
AWAITING_DECISION_SQL = (
    f"SELECT id,revision FROM documents WHERE status='in_review' UNION ALL {SUPERSEDED_SUBMISSIONS_SQL}"
)
SENT_TO_KEVIN_SQL = (
    "SELECT 1 FROM document_reviews r JOIN documents d ON d.id=r.document_id WHERE d.id=? AND ("
    "r.action NOT IN ('submit','publish') OR r.action='submit' AND EXISTS ("
    "SELECT 1 FROM events w WHERE w.kind='document_revised' AND w.task_id IS d.task_id AND CASE WHEN "
    "json_valid(w.body) THEN json_extract(w.body,'$.document_id')=d.id "
    "AND json_extract(w.body,'$.revision')=r.revision+1 "
    "AND coalesce(json_extract(w.body,'$.revised_from'),'in_review')='in_review' END))"
)
DRAFT_RUN_START_SQL = (
    "(SELECT max(w.id) FROM events w WHERE w.task_id=t.id AND w.kind IN ('document_created','document_revised') "
    "AND CASE WHEN json_valid(w.body) THEN json_extract(w.body,'$.document_id')=d.id "
    "AND (w.kind='document_created' OR json_extract(w.body,'$.revised_from')!='draft') END)"
)
LATE_DRAFTS_SQL = (
    f"SELECT d.id {DRAFTS_IN_QUESTION_SQL} AND coalesce(r.action,'')!='request_changes' "
    "AND (t.review_reason='decision' OR r.action IN ('approve','answer') OR (SELECT "
    f"json_extract(s.body,'$.revised_from') FROM events s WHERE s.id={DRAFT_RUN_START_SQL})='published') "
    f"AND d.id NOT IN (SELECT id FROM ({SUPERSEDED_SUBMISSIONS_SQL})) "
    "AND (SELECT max(asked.id) FROM events asked WHERE asked.task_id=t.id AND asked.kind='updated' "
    f"AND CASE WHEN json_valid(asked.body) THEN json_extract(asked.body,'$.status') END='review') < "
    f"{DRAFT_RUN_START_SQL}"
)
SPARE_DRAFTS_SQL = (
    "SELECT u.id FROM documents u WHERE u.status='draft' "
    'AND NOT EXISTS (SELECT 1 FROM document_reviews x WHERE x.document_id=u.id) '
    'AND NOT EXISTS (SELECT 1 FROM document_revisions v JOIN events e ON e.task_id=u.task_id '
    "AND v.actor=CASE e.kind WHEN 'claim_transferred' THEN json_extract(e.body,'$.new_owner') ELSE e.actor END "
    "WHERE v.document_id=u.id AND (e.kind IN ('claim','claim_recovered','claim_resumed','claim_transferred') "
    "OR (e.kind='updated' AND CASE WHEN json_valid(e.body) THEN json_extract(e.body,'$.status') END='review')))"
)
ASIDE_DRAFTS_SQL = f'{LATE_DRAFTS_SQL} UNION {SPARE_DRAFTS_SQL}'
TASK_ID = re.compile(r'(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*-\d+\b')
USER_OWNERS = ('user', 'shared')
REVIEW_EXITS = (
    'Choose the exit that fits: '
    '(1) merged but not live yet: stay in_progress, or status blocked with a blocker whose cause is dependency and '
    'resolution owner is agent; '
    '(2) needs Kevin: claim the ticket and call file_question (a second agent checks it before he sees it); '
    '(3) finished: status done with a result holding the Proof; '
    '(4) a human decision: status review with review_reason decision (put the question and options in reason), '
    'security_close (security-labelled tickets) or proposal_review (the ticket\'s document is submitted).'
)
KEVIN_BLOCKER_REFUSAL = (
    'An agent cannot put Kevin on a block (resolution owner user or shared).'
)
KEVIN_BLOCKER_ALTERNATIVES = (
    'to ask Kevin, claim the ticket and call file_question (for hands_on, say in why what stops every agent and tool '
    'doing it); a second agent checks it, then he gets one question at a time. To wait on anything else, block with '
    'resolution owner agent, dependency_owner or external_party'
)
LEAVE_FOR_KEVIN = 'leave it in review for Kevin; comment on the ticket if something is missing'
REVIEW_EXIT_ACTIONS = (
    'leave it in review for Kevin to approve; or update_task status ready or blocked with reason to withdraw; or '
    'complete to close it once the server verifies it; or cancel with resolution superseded'
)


@dataclass(frozen=True)
class TaskChange:
    old: dict
    values: dict
    data: dict


def review_reason_input(data: dict) -> str | None:
    reason = data.get('review_reason')
    if reason is None:
        return None
    require(
        reason in REVIEW_REASONS,
        f"Invalid review_reason '{reason}'; use one of: {', '.join(REVIEW_REASONS)}. {REVIEW_EXITS}",
    )
    return reason


def refuse_agent_kevin_blocker(blocker: dict | None, actor: str) -> None:
    owner = blocker['resolution']['owner'] if blocker else None
    require(
        actor == HUMAN_ACTOR or owner not in USER_OWNERS,
        f'{KEVIN_BLOCKER_REFUSAL} Instead: {KEVIN_BLOCKER_ALTERNATIVES}.',
        403,
        KEVIN_BLOCKER_ALTERNATIVES,
    )


def refuse_reasonless_submission(problems: list[str]) -> Problem:
    return Problem(
        400,
        'Review is only for human decisions, so this submission needs a review_reason. It could not complete on its '
        'own because: ' + '; '.join(problems) + '. ' + REVIEW_EXITS,
        'review_reason_required',
        {
            'problems': problems,
            'next_action': 'fix the result (check it with validate_proof) and submit_for_review again, or resend with '
            'a review_reason, or use status blocked or done',
        },
    )


def is_security_ticket(task: dict) -> bool:
    return SECURITY_LABEL in label_keys(task['labels'])


def is_investigation(task: dict) -> bool:
    if task['work_type'] in PROPOSAL_WORK_TYPES:
        return True
    return task['work_type'] == 'planned' and task['title'].strip().lower().startswith(INVESTIGATE_PREFIX)


def held_labels(task: dict) -> list[str]:
    return sorted((label_keys(task['labels']) & HUMAN_ONLY_LABELS) | security_marked(task['labels']))


def require_reason_fits(task: dict, reason: str, question: str) -> None:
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
    problems = [SENT_BACK_PROBLEM] if still_sent_back(db, task['id']) else []
    if not is_investigation(task):
        problems.append('only research or proposal tickets, or planned "Investigate:" tickets, close on a document')
    held = human_hold_labels(task)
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
    if submitter == HUMAN_ACTOR:
        return False
    if submitter in UNKNOWN_SUBMITTERS:
        return True
    last_event = db.execute('SELECT max(created_at) FROM events WHERE actor=?', (submitter,)).fetchone()[0]
    last_update = db.execute('SELECT max(updated_at) FROM tasks WHERE updated_by=?', (submitter,)).fetchone()[0]
    last_activity = max(last_event or 0, last_update or 0)
    return last_activity < now - STALE_SUBMITTER_SECONDS


def superseding_task_problem(db: sqlite3.Connection, task: dict, reason: str) -> str:
    named = [found for found in TASK_ID.findall(reason or '') if found != task['id']]
    if not named:
        return 'cancellation.reason must name the superseding ticket id (for example BENCH-12), other than this one'
    for task_id in named:
        row = db.execute('SELECT status,project_id FROM tasks WHERE id=?', (task_id,)).fetchone()
        if row is not None and row['status'] != 'cancelled' and row['project_id'] == task['project_id']:
            return ''
    return f"the superseding ticket {', '.join(named)} does not exist, is cancelled or is in another project"


def review_load(db: sqlite3.Connection) -> dict:
    count = db.execute("SELECT count(*) FROM tasks WHERE status='review'").fetchone()[0]
    warning = None
    if count > REVIEW_LIMIT:
        warning = (
            f'{count} tickets are in review across projects (limit {REVIEW_LIMIT}). Review is only for decisions, '
            'security closes and proposals; the oldest are listed first.'
        )
    return {'count': count, 'limit': REVIEW_LIMIT, 'warning': warning}


def action_item(task: dict) -> dict:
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
