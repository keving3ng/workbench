import hashlib
import json
import sqlite3

from workbench.review_reasons import HUMAN_ACTOR
from workbench.verified_done import guard_problems, security_marked

ASKED_TEXT = ('title', 'description', 'acceptance', 'work_type')
SPOKEN_KINDS = frozenset({
    'review_decided', 'review_withdrawn', 'document_reject', 'document_request_changes', 'auto_done',
})


RELEASE_WAIT_ACTION = 'ships with next self-deploy'
MERGED_WAIT_PROOF = (
    '## Proof\nchange: {commit} on main, pushed to origin/main\n'
    "not verified: the live release; Bullpen's release job had not closed the ticket when the commit went live"
)
OPEN_CHECK_PROBLEM = 'a check is still open'
SELF_PROJECT = 'bullpen'


def asked_fingerprint(asked: dict) -> str:
    bound = [*(asked[name] for name in ASKED_TEXT), sorted(asked['labels'])]
    return hashlib.sha256(json.dumps(bound).encode()).hexdigest()


def readable_asked(asked: object) -> bool:
    return (isinstance(asked, dict) and all(isinstance(asked.get(name), str) for name in ASKED_TEXT)
            and isinstance(asked.get('labels'), list) and all(isinstance(label, str) for label in asked['labels']))


def awaits_release(task: dict) -> bool:
    blocker = task['blocker'] or {}
    owner = (blocker.get('resolution') or {}).get('owner')
    return task['status'] == 'blocked' and blocker.get('cause') == 'dependency' and owner == 'agent'


def wait_problems(db: sqlite3.Connection, resolution: dict, project_id: str) -> list[str]:
    condition = resolution.get('condition')
    named = (resolution.get('task_id') or '').strip().upper()
    problems = []
    if condition and condition['kind'] not in ('commit_live', 'finished_live'):
        problems.append('the wait is not for a live commit')
    if condition and condition.get('project') != project_id:
        problems.append('the commit is named for another project')
    if condition and condition['kind'] == 'finished_live':
        if condition['open_check']:
            problems.append(OPEN_CHECK_PROBLEM)
        if not condition.get('set_with_authority'):
            problems.append('the wait was not set by a human or by the agent holding the claim')
    if named and not db.execute("SELECT 1 FROM tasks WHERE id=? AND status='done'", (named,)).fetchone():
        problems.append(f'the named task {named} is not done')
    return problems


def waits_only_for_the_release(resolution: dict) -> bool:
    condition = resolution.get('condition') or {}
    return (resolution.get('action') == RELEASE_WAIT_ACTION and condition.get('kind') == 'finished_live'
            and condition.get('proof') == MERGED_WAIT_PROOF.format(commit=condition.get('commit')))


def waits_for_these(db: sqlite3.Connection, task: dict, commits: list[str]) -> bool:
    resolution = task['blocker']['resolution']
    wanted = (resolution.get('condition') or {}).get('commit')
    if resolution.get('condition') and not any(
        wanted and (sha.startswith(wanted) or wanted.startswith(sha)) for sha in commits
    ):
        return False
    problems = wait_problems(db, resolution, task['project_id'])
    if waits_only_for_the_release(resolution):
        problems = [problem for problem in problems if problem != OPEN_CHECK_PROBLEM]
    return not problems


def closed_before(event: sqlite3.Row) -> bool:
    if event['kind'] != 'updated':
        return False
    try:
        changes = json.loads(event['body'])
    except (ValueError, RecursionError):
        return True
    return not isinstance(changes, dict) or changes.get('status') in ('done', 'cancelled')


def kevin_spoke_or_was_asked(db: sqlite3.Connection, task_id: str) -> bool:
    record = db.execute(
        "SELECT 1 FROM boardroom_records WHERE (kind='ticket_decision' OR (kind='ask' AND status='live')) "
        "AND json_extract(body,'$.task_id')=?", (task_id,),
    ).fetchone()
    events = db.execute('SELECT kind, actor, body FROM events WHERE task_id=?', (task_id,)).fetchall()
    return record is not None or any(
        event['kind'] in SPOKEN_KINDS or closed_before(event)
        or (event['actor'] == 'human' and event['kind'] != 'created')
        for event in events
    )


def overtakes_a_human_wait(event: sqlite3.Row) -> bool:
    if event['kind'] in SPOKEN_KINDS or closed_before(event):
        return True
    if event['actor'] == HUMAN_ACTOR:
        return event['kind'] == 'comment'
    if event['kind'] != 'updated':
        return False
    try:
        return not {*ASKED_TEXT, 'labels', 'depends_on', 'parent_id'}.isdisjoint(json.loads(event['body']))
    except (TypeError, ValueError, RecursionError):
        return True


def human_wait_is_current(db: sqlite3.Connection, task_id: str, set_at: object) -> bool:
    if not isinstance(set_at, float):
        return False
    record = db.execute(
        "SELECT 1 FROM boardroom_records WHERE (kind='ticket_decision' OR (kind='ask' AND status='live')) "
        "AND json_extract(body,'$.task_id')=? AND created_at>=?", (task_id, set_at),
    ).fetchone()
    events = db.execute(
        'SELECT kind, actor, body FROM events WHERE task_id=? AND created_at>=?', (task_id, set_at),
    ).fetchall()
    return record is None and not any(overtakes_a_human_wait(event) for event in events)


def agent_wait_problems(db: sqlite3.Connection, row: sqlite3.Row, condition: dict) -> list[str]:
    if condition.get('set_by') == HUMAN_ACTOR:
        current = human_wait_is_current(db, row['id'], condition.get('set_at'))
        return [] if current else ['Kevin decided or the ticket changed after the wait was set']
    problems = []
    if row['project_id'] == SELF_PROJECT:
        problems.append('only a confirmed live release or Kevin closes a Bullpen ticket, not an agent-set wait')
    if kevin_spoke_or_was_asked(db, row['id']):
        problems.append('Kevin has spoken on this ticket or been asked about it')
    return problems


def text_is_the_creators(task: dict) -> bool:
    return task['text_edited_by_authenticated'] is True and task['text_edited_by'] == task['created_by']


def retyped_by_agent(db: sqlite3.Connection, task_id: str) -> bool:
    edits = db.execute(
        "SELECT body FROM events WHERE task_id=? AND kind='updated' AND actor!=?", (task_id, HUMAN_ACTOR),
    ).fetchall()
    try:
        return any('work_type' in json.loads(edit['body']) for edit in edits)
    except (TypeError, ValueError, RecursionError):
        return True


def confirmed_close_allowed(
    db: sqlite3.Connection, task: dict, project_id: str, commits: list[str], judged: str
) -> bool:
    if task['project_id'] != project_id or not awaits_release(task) or task.get('dispatch_hold'):
        return False
    if judged != asked_fingerprint(task) or security_marked(task['labels']):
        return False
    if not text_is_the_creators(task) or retyped_by_agent(db, task['id']):
        return False
    if not waits_for_these(db, task, commits):
        return False
    unfinished = db.execute(
        'SELECT 1 FROM dependencies d JOIN tasks p ON p.id=d.depends_on '
        "WHERE d.task_id=? AND p.status!='done'", (task['id'],),
    ).fetchone()
    return unfinished is None and not guard_problems(db, task) and not kevin_spoke_or_was_asked(db, task['id'])
