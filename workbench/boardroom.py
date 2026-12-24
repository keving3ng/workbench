import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass

from workbench.blockers import QUESTION_KINDS, QUESTION_OPTION_CHARS, QUESTION_OPTIONS_LIMIT
from workbench.errors import Problem, require

THREAD_KINDS = ('thread_open', 'thread_post', 'thread_close')
BOARDROOM_KINDS = ('decision', 'initiative', 'key_result', 'change', 'budget', 'role', 'ask', *THREAD_KINDS)
DEDICATED_KINDS = ('ask', *THREAD_KINDS)
THREAD_AUTHORS = {'leon': 'Leon', 'chief-of-staff': 'Chief of Staff'}
TELEGRAM_MESSAGE_LIMIT = 4096
RECORD_STATUSES = ('live', 'superseded')


def ensure_boardroom_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS boardroom_records (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        subject_key TEXT,
        status TEXT NOT NULL DEFAULT 'live',
        superseded_by TEXT REFERENCES boardroom_records(id),
        body TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at REAL NOT NULL)''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS boardroom_one_live_decision
        ON boardroom_records(subject_key)
        WHERE kind = 'decision' AND status = 'live' AND subject_key IS NOT NULL''')
    ensure_resolution_index(db)
    ensure_confirmation_index(db)


def validate_record(kind: str, subject_key: str | None, body: dict) -> None:
    require(kind in BOARDROOM_KINDS, f'kind must be one of {", ".join(BOARDROOM_KINDS)}')
    require(subject_key is None or (isinstance(subject_key, str) and subject_key.strip() != ''),
            'subject_key must be a non-empty string or null')
    require(isinstance(body, dict), 'body must be an object')
    if kind == 'initiative':
        ticket_ids = body.get('ticket_ids', [])
        require(isinstance(ticket_ids, list) and all(isinstance(item, str) for item in ticket_ids),
                'initiative.ticket_ids must be a list of ticket ids')


def live_decision_for(db: sqlite3.Connection, subject_key: str) -> str | None:
    row = db.execute(
        "SELECT id FROM boardroom_records WHERE kind = 'decision' AND status = 'live' AND subject_key = ?",
        (subject_key,),
    ).fetchone()
    return row['id'] if row else None


def retire_superseded(db: sqlite3.Connection, old_id: str) -> None:
    updated = db.execute(
        "UPDATE boardroom_records SET status = 'superseded' WHERE id = ? AND status = 'live'",
        (old_id,),
    ).rowcount
    require(updated == 1, f'Record {old_id} is not live and cannot be superseded', 409)


def link_superseded(db: sqlite3.Connection, old_id: str, new_id: str) -> None:
    db.execute('UPDATE boardroom_records SET superseded_by = ? WHERE id = ?', (new_id, old_id))


def check_decision_slot(db: sqlite3.Connection, kind: str, subject_key: str | None, supersedes: str | None) -> None:
    if kind != 'decision' or subject_key is None:
        return
    live_id = live_decision_for(db, subject_key)
    if live_id is None or live_id == supersedes:
        return
    raise Problem(
        409,
        f'A live decision already exists for subject_key "{subject_key}" ({live_id}). '
        'Supersede it explicitly to replace it.',
        'decision_subject_taken',
    )


def insert_record(db: sqlite3.Connection, kind: str, subject_key: str | None, body: dict, actor: str) -> str:
    record_id = f'BR-{secrets.token_hex(4).upper()}'
    db.execute(
        'INSERT INTO boardroom_records(id,kind,subject_key,status,superseded_by,body,created_by,created_at) '
        'VALUES(?,?,?,?,?,?,?,?)',
        (record_id, kind, subject_key, 'live', None, json.dumps(body, sort_keys=True), actor, time.time()),
    )
    return record_id


def search_records(
        db: sqlite3.Connection, kind: str | None, subject_key: str | None, include_superseded: bool,
) -> list[dict]:
    clauses: list[str] = []
    params: list[str] = []
    if kind is not None:
        clauses.append('kind = ?')
        params.append(kind)
    if subject_key is not None:
        clauses.append('subject_key = ?')
        params.append(subject_key)
    if not include_superseded:
        clauses.append("status = 'live'")
    where = f'WHERE {" AND ".join(clauses)}' if clauses else ''
    rows = db.execute(
        f'SELECT id,kind,subject_key,status,superseded_by,body,created_by,created_at '
        f'FROM boardroom_records {where} ORDER BY created_at, id',
        params,
    ).fetchall()
    return [record_view(row) for row in rows]


def record_view(row: sqlite3.Row) -> dict:
    return {
        'id': row['id'],
        'kind': row['kind'],
        'subject_key': row['subject_key'],
        'status': row['status'],
        'superseded_by': row['superseded_by'],
        'body': json.loads(row['body']),
        'created_by': row['created_by'],
        'created_at': row['created_at'],
    }


ASK_FIELDS = ('what', 'why', 'default_action')
ASK_OUTCOMES = ('approved', 'rejected')


def ensure_resolution_index(db: sqlite3.Connection) -> None:
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS boardroom_one_resolution_per_ask_version
        ON boardroom_records(subject_key) WHERE kind = 'ask_resolution' ''')


def ensure_confirmation_index(db: sqlite3.Connection) -> None:
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS boardroom_one_confirmation_per_question
        ON boardroom_records(subject_key) WHERE kind = 'ask_confirmation' ''')


def validate_ask(body: dict) -> None:
    for field in ASK_FIELDS:
        value = body.get(field)
        require(isinstance(value, str) and value.strip() != '', f'ask.{field} must be a non-empty string')
    deadline = body.get('deadline')
    require(isinstance(deadline, (int, float)) and not isinstance(deadline, bool), 'ask.deadline must be a timestamp')


def ask_resolution_key(ask_id: str, version: int) -> str:
    return f'{ask_id}@v{version}'


def live_ask_row(db: sqlite3.Connection, ask_id: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM boardroom_records WHERE id = ? AND kind = 'ask'", (ask_id,)).fetchone()
    require(row is not None, f'Ask {ask_id} not found', 404)
    return row


@dataclass(frozen=True)
class AskResolution:
    ask_id: str
    version: int
    outcome: str
    actor: str
    reported_approver: str | None = None


def resolve_ask(db: sqlite3.Connection, request: AskResolution) -> dict:
    ask_id, version, outcome = request.ask_id, request.version, request.outcome
    require(isinstance(version, int) and not isinstance(version, bool), 'version must be an integer', 400)
    key = ask_resolution_key(ask_id, version)
    existing = db.execute(
        "SELECT id, body FROM boardroom_records WHERE kind = 'ask_resolution' AND subject_key = ?", (key,),
    ).fetchone()
    if existing is not None:
        require(json.loads(existing['body'])['outcome'] == outcome,
                f'Ask {ask_id} version {version} was already resolved differently', 409)
        return record_view(db.execute('SELECT * FROM boardroom_records WHERE id = ?', (existing['id'],)).fetchone())
    ask = live_ask_row(db, ask_id)
    body = json.loads(ask['body'])
    if is_question(body):
        require(outcome in body['options'], 'outcome must be one of the question options', 400)
        require(question_is_open_for_answer(db, record_view(ask)),
                f'Question {ask_id} is not confirmed or is already answered', 409)
    else:
        require(outcome in ASK_OUTCOMES, f'outcome must be one of {", ".join(ASK_OUTCOMES)}')
    require(ask['status'] == 'live' and body.get('version') == version,
            f'Ask {ask_id} version {version} is stale; reload the Ask and try again', 409)
    require(body.get('deadline') is None or time.time() < body['deadline'],
            f'Ask {ask_id} has expired and cannot be resolved', 409)
    resolution = {'ask': ask_id, 'version': version, 'outcome': outcome}
    if request.reported_approver is not None:
        resolution['reported_approver'] = request.reported_approver
    resolution_id = insert_record(db, 'ask_resolution', key, resolution, request.actor)
    return record_view(db.execute('SELECT * FROM boardroom_records WHERE id = ?', (resolution_id,)).fetchone())


QUESTION_TEXT_FIELDS = ('what', 'why', 'recommendation')
QUESTION_CONFIRM_DECISIONS = ('confirm', 'decline')
QUESTION_REASON_CHARS = 2000
QUESTION_OPTIONS_MINIMUM = 2


def validate_question(body: dict) -> dict:
    for field in QUESTION_TEXT_FIELDS:
        value = body.get(field)
        require(isinstance(value, str) and value.strip() != '', f'question.{field} must be a non-empty string')
    kind = body.get('kind')
    require(kind in QUESTION_KINDS, 'question.kind must be one of ' + ', '.join(QUESTION_KINDS))
    options = body.get('options')
    require(
        isinstance(options, list) and QUESTION_OPTIONS_MINIMUM <= len(options) <= QUESTION_OPTIONS_LIMIT
        and all(isinstance(option, str) and 0 < len(option.strip()) <= QUESTION_OPTION_CHARS for option in options),
        f'question.options must be 2 to {QUESTION_OPTIONS_LIMIT} entries of up to {QUESTION_OPTION_CHARS} characters',
    )
    return {
        'what': body['what'].strip(),
        'why': body['why'].strip(),
        'recommendation': body['recommendation'].strip(),
        'kind': kind,
        'options': [option.strip() for option in options],
    }


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest() if token else ''


def file_question(db: sqlite3.Connection, body: dict, actor: str, token_digest: str) -> dict:
    question = validate_question(body)
    record_id = insert_record(
        db, 'ask', None,
        {**question, 'question': True, 'version': 1, 'deadline': None, 'default_action': ''},
        actor,
    )
    insert_record(db, 'ask_filer', record_id, {'token_digest': token_digest}, actor)
    row = db.execute('SELECT * FROM boardroom_records WHERE id = ?', (record_id,)).fetchone()
    return record_view(row)


def filer_digest(db: sqlite3.Connection, ask_id: str) -> str:
    row = db.execute(
        "SELECT body FROM boardroom_records WHERE kind = 'ask_filer' AND subject_key = ?", (ask_id,),
    ).fetchone()
    return json.loads(row['body'])['token_digest'] if row is not None else ''


def confirm_question(db: sqlite3.Connection, ask_id: str, data: dict, confirmer: str, token_digest: str) -> dict:
    row = live_ask_row(db, ask_id)
    body = json.loads(row['body'])
    require(is_question(body), f'Ask {ask_id} is not a question', 409)
    require(not ask_is_resolved(db, record_view(row)), f'Question {ask_id} is already answered', 409)
    require(
        confirmer.strip() not in ('', 'unknown') and token_digest != '',
        'A question can be confirmed only by a named agent with a token', 403,
    )
    require(
        confirmer != row['created_by'] and token_digest != filer_digest(db, ask_id),
        'The agent that filed a question cannot confirm it', 403,
    )
    version = data.get('version')
    require(isinstance(version, int) and not isinstance(version, bool), 'version must be an integer', 400)
    require(version == body['version'], f'Question {ask_id} version {version} is stale; reload and try again', 409)
    decision = data.get('decision')
    require(decision in QUESTION_CONFIRM_DECISIONS, 'decision must be confirm or decline')
    reason = data.get('reason')
    require(isinstance(reason, str) and 0 < len(reason.strip()) <= QUESTION_REASON_CHARS,
            f'reason is required (up to {QUESTION_REASON_CHARS} characters)')
    confirmation = {'ask': ask_id, 'version': version, 'decision': decision, 'reason': reason.strip(),
                    'confirmer': confirmer}
    existing = db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind = 'ask_confirmation' AND subject_key = ?", (ask_id,),
    ).fetchone()
    require(existing is None, f'Question {ask_id} was already decided', 409)
    record_id = insert_record(db, 'ask_confirmation', ask_id, confirmation, confirmer)
    return record_view(db.execute('SELECT * FROM boardroom_records WHERE id = ?', (record_id,)).fetchone())


def refuse_web_answer_to_question(db: sqlite3.Connection, ask_id: str) -> None:
    row = db.execute("SELECT body FROM boardroom_records WHERE id = ? AND kind = 'ask'", (ask_id,)).fetchone()
    if row is None:
        return
    require(not is_question(json.loads(row['body'])),
            'Questions are answered in Telegram for now; the website only shows them', 403)


def require_same_kind(db: sqlite3.Connection, superseded_id: str, kind: str) -> None:
    row = db.execute('SELECT kind FROM boardroom_records WHERE id = ?', (superseded_id,)).fetchone()
    require(row is not None, f'Record {superseded_id} not found', 404)
    require(row['kind'] == kind,
            f'Record {superseded_id} is a {row["kind"]}, not a {kind}, and cannot supersede one', 400)


def initiative_summary(db: sqlite3.Connection) -> dict:
    tickets = db.execute('SELECT id, status, labels FROM tasks').fetchall()
    known = {row['id']: row for row in tickets}
    rows: list[dict] = []
    linked_all: set[str] = set()
    for record in search_records(db, 'initiative', None, False):
        linked = record['body'].get('ticket_ids', [])
        linked_all.update(linked)
        present = [ticket_id for ticket_id in linked if ticket_id in known]
        rows.append({
            'id': record['id'],
            'subject_key': record['subject_key'],
            'linked': len(present),
            'done': sum(1 for ticket_id in present if known[ticket_id]['status'] == 'done'),
            'hidden': len(linked) - len(present),
        })
    unlinked = [
        row['id'] for row in tickets
        if 'boardroom' in json.loads(row['labels']) and row['id'] not in linked_all
    ]
    return {
        'initiatives': rows,
        'unlinked': len(unlinked),
        'hidden': sum(row['hidden'] for row in rows),
    }


def open_asks(db: sqlite3.Connection) -> list[dict]:
    now = time.time()
    rows = db.execute("SELECT * FROM boardroom_records WHERE kind = 'ask' AND status = 'live'").fetchall()
    asks: list[dict] = []
    questions: list[dict] = []
    for row in rows:
        view = record_view(row)
        body = view['body']
        if is_question(body):
            if question_is_open_for_answer(db, view):
                questions.append(view)
            continue
        if body['deadline'] <= now:
            continue
        if not ask_is_resolved(db, view):
            asks.append(view)
    return asks + next_question(questions)


def ask_is_resolved(db: sqlite3.Connection, view: dict) -> bool:
    key = ask_resolution_key(view['id'], view['body']['version'])
    return db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind = 'ask_resolution' AND subject_key = ?", (key,),
    ).fetchone() is not None


def is_question(body: dict) -> bool:
    return body.get('question') is True


def question_is_open_for_answer(db: sqlite3.Connection, view: dict) -> bool:
    if ask_is_resolved(db, view):
        return False
    confirmation = db.execute(
        "SELECT body FROM boardroom_records WHERE kind = 'ask_confirmation' AND subject_key = ?", (view['id'],),
    ).fetchone()
    return confirmation is not None and json.loads(confirmation['body'])['decision'] == 'confirm'


QUESTION_PRIORITY = {'money_or_player_data': 0}


def next_question(questions: list[dict]) -> list[dict]:
    ordered = sorted(questions, key=lambda view: (
        QUESTION_PRIORITY.get(view['body']['kind'], 1), view['created_at'],
    ))
    return ordered[:1]


def thread_close_body(thread: str, memory_diff: list[str], no_changes: bool) -> dict:
    require(isinstance(thread, str) and thread.strip() != '', 'thread must be a non-empty string')
    require(isinstance(memory_diff, list) and all(isinstance(item, str) for item in memory_diff),
            'memory_diff must be a list of record ids')
    require(isinstance(no_changes, bool), 'no_changes must be true or false')
    return {
        'thread': thread,
        'memory_diff': memory_diff,
        'no_changes': no_changes,
        'flagged': not memory_diff and not no_changes,
    }


def missing_record_ids(db: sqlite3.Connection, record_ids: list[str]) -> list[str]:
    return [record_id for record_id in record_ids if db.execute(
        'SELECT 1 FROM boardroom_records WHERE id = ?', (record_id,),
    ).fetchone() is None]


def flagged_thread_closes(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(
        "SELECT * FROM boardroom_records WHERE kind = 'thread_close' AND status = 'live' ORDER BY created_at, id",
    ).fetchall()
    return [view for view in (record_view(row) for row in rows) if view['body']['flagged']]


def non_empty_text(value: object, field: str) -> str:
    require(isinstance(value, str) and value.strip() != '', f'{field} must be a non-empty string')
    return value


def thread_rows(db: sqlite3.Connection, thread: str) -> list[dict]:
    rows = db.execute(
        'SELECT * FROM boardroom_records WHERE subject_key = ? AND kind IN (?,?,?) ORDER BY created_at, id',
        (thread, *THREAD_KINDS),
    ).fetchall()
    return [record_view(row) for row in rows]


def require_open_thread(db: sqlite3.Connection, thread: str) -> None:
    kinds = {row['kind'] for row in thread_rows(db, thread)}
    require('thread_open' in kinds, f'Thread {thread} has not been opened', 404)
    require('thread_close' not in kinds, f'Thread {thread} is closed', 409)


def open_thread_record(db: sqlite3.Connection, thread: str, title: str, actor: str) -> str:
    non_empty_text(thread, 'thread')
    non_empty_text(title, 'title')
    require(not thread_rows(db, thread), f'Thread {thread} already exists', 409)
    return insert_record(db, 'thread_open', thread, {'thread': thread, 'title': title}, actor)


def post_record(db: sqlite3.Connection, thread: str, body: dict, actor: str) -> str:
    author = body.get('author')
    require(author in THREAD_AUTHORS, f'author must be one of {", ".join(THREAD_AUTHORS)}')
    text = non_empty_text(body.get('text'), 'text')
    records = body.get('records', [])
    require(isinstance(records, list) and all(isinstance(item, str) for item in records),
            'records must be a list of record ids')
    missing = missing_record_ids(db, records)
    require(not missing, f'records names records that do not exist: {", ".join(missing)}', 400)
    require_open_thread(db, thread)
    return insert_record(db, 'thread_post', thread, {'author': author, 'text': text, 'records': records}, actor)


def thread_view(db: sqlite3.Connection, thread: str) -> dict:
    rows = thread_rows(db, thread)
    opened = next((row for row in rows if row['kind'] == 'thread_open'), None)
    require(opened is not None, f'Thread {thread} has not been opened', 404)
    closed = next((row for row in rows if row['kind'] == 'thread_close'), None)
    posts = [row for row in rows if row['kind'] == 'thread_post']
    return {
        'thread': thread,
        'title': opened['body']['title'],
        'status': 'closed' if closed else 'open',
        'opened': opened,
        'posts': posts,
        'close': closed,
        'telegram': telegram_messages(opened, posts, closed),
    }


def post_line(post: dict) -> str:
    body = post['body']
    line = f"{THREAD_AUTHORS[body['author']]}: {body['text']}"
    if body['records']:
        line += f"\nRecorded: {', '.join(body['records'])}"
    return line


def close_line(close: dict | None) -> str | None:
    if close is None:
        return None
    body = close['body']
    if body['memory_diff']:
        return f"Closed. Memory diff: {', '.join(body['memory_diff'])}"
    if body['no_changes']:
        return 'Closed. Nothing to remember.'
    return 'Closed with no memory diff. Flagged for review.'


def split_long(text: str) -> list[str]:
    return [text[start:start + TELEGRAM_MESSAGE_LIMIT] for start in range(0, len(text), TELEGRAM_MESSAGE_LIMIT)]


def telegram_messages(opened: dict, posts: list[dict], close: dict | None) -> list[str]:
    parts = [f"Boardroom thread: {opened['body']['title']}", *(post_line(post) for post in posts)]
    ending = close_line(close)
    if ending is not None:
        parts.append(ending)
    messages: list[str] = []
    for part in (piece for item in parts for piece in split_long(item)):
        if messages and len(messages[-1]) + 2 + len(part) <= TELEGRAM_MESSAGE_LIMIT:
            messages[-1] += '\n\n' + part
        else:
            messages.append(part)
    return messages
