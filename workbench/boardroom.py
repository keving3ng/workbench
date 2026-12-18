"""Boardroom records: typed, append-only company records (decisions, initiatives, asks) in Workbench's database."""
import json
import secrets
import sqlite3
import time

from workbench.errors import Problem, require

BOARDROOM_KINDS = ('decision', 'initiative', 'key_result', 'change', 'budget', 'role', 'ask', 'thread_close')
# Kinds with dedicated write paths; the generic record path refuses them.
DEDICATED_KINDS = ('ask', 'thread_close')
RECORD_STATUSES = ('live', 'superseded')


def ensure_boardroom_table(db: sqlite3.Connection) -> None:
    """Additive and idempotent: safe to run on every start."""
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
    """Mark the replaced record as no longer live, before the insert, so the live-decision index allows the new row."""
    updated = db.execute(
        "UPDATE boardroom_records SET status = 'superseded' WHERE id = ? AND status = 'live'",
        (old_id,),
    ).rowcount
    require(updated == 1, f'Record {old_id} is not live and cannot be superseded', 409)


def link_superseded(db: sqlite3.Connection, old_id: str, new_id: str) -> None:
    """Point the replaced record at its replacement. Runs after the insert so the foreign key resolves."""
    db.execute('UPDATE boardroom_records SET superseded_by = ? WHERE id = ?', (new_id, old_id))


def check_decision_slot(db: sqlite3.Connection, kind: str, subject_key: str | None, supersedes: str | None) -> None:
    """A second live Decision on the same subject_key is refused unless it supersedes the first."""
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
    """Insert a live record. Callers check the decision slot and handle supersession around this call."""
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
    """One resolution per Ask version: a second resolution must match the first or is refused."""
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS boardroom_one_resolution_per_ask_version
        ON boardroom_records(subject_key) WHERE kind = 'ask_resolution' ''')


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


def resolve_ask(db: sqlite3.Connection, ask_id: str, version: int, outcome: str, approver: str) -> dict:
    """Compare-and-set: only the live version, before its deadline, resolves.

    The same outcome again is idempotent."""
    require(outcome in ASK_OUTCOMES, f'outcome must be one of {", ".join(ASK_OUTCOMES)}')
    ask = live_ask_row(db, ask_id)
    body = json.loads(ask['body'])
    require(ask['status'] == 'live' and body.get('version') == version,
            f'Ask {ask_id} version {version} is stale; reload the Ask and try again', 409)
    require(time.time() < body['deadline'], f'Ask {ask_id} has expired and cannot be resolved', 409)
    key = ask_resolution_key(ask_id, version)
    existing = db.execute(
        "SELECT id, body FROM boardroom_records WHERE kind = 'ask_resolution' AND subject_key = ?", (key,),
    ).fetchone()
    if existing is not None:
        require(json.loads(existing['body'])['outcome'] == outcome,
                f'Ask {ask_id} version {version} was already resolved differently', 409)
        return record_view(db.execute('SELECT * FROM boardroom_records WHERE id = ?', (existing['id'],)).fetchone())
    resolution_id = insert_record(
        db, 'ask_resolution', key, {'ask': ask_id, 'version': version, 'outcome': outcome}, approver,
    )
    return record_view(db.execute('SELECT * FROM boardroom_records WHERE id = ?', (resolution_id,)).fetchone())


def require_same_kind(db: sqlite3.Connection, superseded_id: str, kind: str) -> None:
    """A record may only replace one of its own kind, so a generic write cannot retire an Ask or another type."""
    row = db.execute('SELECT kind FROM boardroom_records WHERE id = ?', (superseded_id,)).fetchone()
    require(row is not None, f'Record {superseded_id} not found', 404)
    require(row['kind'] == kind,
            f'Record {superseded_id} is a {row["kind"]}, not a {kind}, and cannot supersede one', 400)


def initiative_summary(db: sqlite3.Connection) -> dict:
    """Initiatives with explicit ticket links. Links are ids, not tags, so retagging a ticket never drops it."""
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
    """Live Asks that have no resolution for their current version and have not passed their deadline."""
    now = time.time()
    rows = db.execute("SELECT * FROM boardroom_records WHERE kind = 'ask' AND status = 'live'").fetchall()
    asks: list[dict] = []
    for row in rows:
        view = record_view(row)
        body = view['body']
        if body['deadline'] <= now:
            continue
        key = ask_resolution_key(view['id'], body['version'])
        resolved = db.execute(
            "SELECT 1 FROM boardroom_records WHERE kind = 'ask_resolution' AND subject_key = ?", (key,),
        ).fetchone()
        if resolved is None:
            asks.append(view)
    return asks


def thread_close_body(thread: str, memory_diff: list[str], no_changes: bool) -> dict:
    """A thread that closes with no memory diff and without saying nothing changed is flagged for the Chief of Staff."""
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
