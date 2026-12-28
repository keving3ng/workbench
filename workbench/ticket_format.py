import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from workbench import progress
from workbench import ticket_schema as schema
from workbench.errors import Problem, require, string
from workbench.redaction import redact
from workbench.review_reasons import HUMAN_ACTOR, USER_OWNERS
from workbench.verified_done import PROOF_EXEMPT_WORK_TYPES, proof_block_problems

STRICT_ENV = 'WORKBENCH_STRICT_SCHEMA'
PARKED_PRIORITY = 3
CHARS_PER_TOKEN = 4
LINK_LIMIT = 30
NEVER_SAVED = ('_settle_open_question',)
WARNING_EVENT = 'schema_warning'
WARNING_CHARS = 300
WARNING_SCAN_CHARS = 2000
WARNING_LIMIT = 20
FIELD_PATH = re.compile(r'[A-Za-z_]\w{0,39}(\[\d{1,4}\])?(\.[A-Za-z_]\w{0,39}(\[\d{1,4}\])?){0,4}', re.ASCII)
UNNAMED_FIELD = '[unrecognized field]'
STATE_DONE = ('done', 'cancelled')


def strict_schema(operation: str) -> bool:
    mode = os.environ.get(STRICT_ENV, '').strip().lower()
    return mode in ('1', 'true', 'on') or (mode == 'comments' and operation == 'comment')


def rule_triggers() -> dict[str, tuple[str, str]]:
    types = schema.sql_list(schema.COMMENT_TYPES)
    return {
        'comment_details_rules': ('BEFORE INSERT ON comment_details', f"""
            SELECT RAISE(ABORT,'comment_details: unknown type')
                WHERE NEW.type IS NOT NULL AND NEW.type NOT IN ({types});
            SELECT RAISE(ABORT,'comment_details: fields do not match the type')
                WHERE NEW.conforms=1 AND NEW.type IS NOT NULL AND NOT coalesce({schema.sql_comment_rule()},0);
            SELECT RAISE(ABORT,'comment_details: no such comment on this ticket') WHERE NOT EXISTS
                (SELECT 1 FROM events WHERE id=NEW.event_id AND task_id IS NEW.task_id
                 AND kind IN ('comment','activity'));"""),
        'comment_details_fixed': ('BEFORE UPDATE ON comment_details',
                                  "SELECT RAISE(ABORT,'comment_details rows are never rewritten');"),
        'comment_details_kept': ('BEFORE DELETE ON comment_details',
                                 "SELECT RAISE(ABORT,'comment_details rows are never deleted');"),
        'ticket_now_rules': ('BEFORE INSERT ON ticket_now', f"""
            SELECT RAISE(ABORT,'ticket_now: text over the limit') WHERE NEW.conforms=1
                AND (length(NEW.next)>{schema.NOW_CHARS} OR length(NEW.waiting_for)>{schema.NOW_CHARS});
            SELECT RAISE(ABORT,'ticket_now: no such ticket')
                WHERE NOT EXISTS (SELECT 1 FROM tasks WHERE id=NEW.task_id);"""),
        'inferred_dependencies_rules': ('BEFORE INSERT ON inferred_dependencies', f"""
            SELECT RAISE(ABORT,'inferred_dependencies: not a dependency') WHERE NOT EXISTS
                (SELECT 1 FROM dependencies WHERE task_id=NEW.task_id AND depends_on=NEW.depends_on);
            SELECT RAISE(ABORT,'inferred_dependencies: reason must be 1 to {schema.INFERRED_CHARS} characters')
                WHERE length(trim(NEW.reason)) NOT BETWEEN 1 AND {schema.INFERRED_CHARS};"""),
        'inferred_dependency_gone': (
            'AFTER DELETE ON dependencies',
            'DELETE FROM inferred_dependencies WHERE task_id=OLD.task_id AND depends_on=OLD.depends_on;'),
        'status_mark': ("""AFTER UPDATE OF status, blocker ON tasks
            WHEN (OLD.status IS NOT NEW.status AND NOT (OLD.status='ready' AND NEW.status='in_progress'))
            OR OLD.blocker IS NOT NEW.blocker""", """
            INSERT OR IGNORE INTO status_marks(task_id,mark) VALUES(NEW.id,0);
            UPDATE status_marks SET mark=mark+1 WHERE task_id=NEW.id;"""),
    }


def ensure_format_schema(db: sqlite3.Connection) -> None:
    columns = {row[1] for row in db.execute('PRAGMA table_info(tasks)')}
    if 'context' not in columns:
        db.execute("ALTER TABLE tasks ADD COLUMN context TEXT NOT NULL DEFAULT ''")
    if 'links' not in columns:
        db.execute("ALTER TABLE tasks ADD COLUMN links TEXT NOT NULL DEFAULT '[]' "
                   "CHECK (json_valid(links) AND json_type(links)='array')")
    db.execute(f'''CREATE TABLE IF NOT EXISTS comment_details (
        event_id INTEGER PRIMARY KEY, task_id TEXT, type TEXT,
        fields TEXT NOT NULL CHECK (json_valid(fields) AND json_type(fields)='object'),
        links TEXT NOT NULL CHECK (json_valid(links) AND json_type(links)='array'),
        schema_version INTEGER NOT NULL CHECK (schema_version>={schema.SCHEMA_VERSION}),
        conforms INTEGER NOT NULL CHECK (conforms IN (0,1)))''')
    db.execute('CREATE INDEX IF NOT EXISTS comment_details_task ON comment_details(task_id)')
    db.execute('''CREATE TABLE IF NOT EXISTS ticket_now (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, next TEXT NOT NULL, waiting_for TEXT NOT NULL,
        author TEXT NOT NULL, at REAL NOT NULL, mark INTEGER NOT NULL,
        conforms INTEGER NOT NULL CHECK (conforms IN (0,1)))''')
    db.execute('CREATE INDEX IF NOT EXISTS ticket_now_task ON ticket_now(task_id,id)')
    db.execute('CREATE TABLE IF NOT EXISTS status_marks (task_id TEXT PRIMARY KEY, mark INTEGER NOT NULL)')
    db.execute('''CREATE TABLE IF NOT EXISTS inferred_dependencies (
        task_id TEXT NOT NULL, depends_on TEXT NOT NULL, reason TEXT NOT NULL, author TEXT NOT NULL,
        at REAL NOT NULL, PRIMARY KEY(task_id, depends_on))''')
    for name, (event, body) in rule_triggers().items():
        db.execute(f'DROP TRIGGER IF EXISTS {name}')
        db.execute(f'CREATE TRIGGER {name} {event} BEGIN {body} END')


def clip(text: str, limit: int) -> str:
    flat = ' '.join(text.split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + '…'


def iso_day(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime('%Y-%m-%d')


def link_kind(target: str) -> str:
    kind = schema.reference_kind(target.upper() if target.lower().startswith('doc-') else target)
    return kind if kind in ('ticket', 'document') else 'other'


def link_problems(raw: object) -> list[dict]:
    if raw is None:
        return []
    example = [{'target': 'BENCH-2', 'when': 'you touch the queue'}]
    if not isinstance(raw, list) or len(raw) > LINK_LIMIT or not all(isinstance(item, dict) for item in raw):
        return [schema.problem('links', f'a list of up to {LINK_LIMIT} objects', example)]
    found = []
    for index, item in enumerate(raw):
        prefix = f'links[{index}].'
        found += schema.unknown_keys(item, tuple(part.name for part in schema.LINK_FIELDS), prefix)
        found += schema.field_problems(schema.LINK_FIELDS, item, prefix)
        if isinstance(item.get('target'), str) and link_kind(item['target']) == 'other' and not item.get('summary'):
            summary = schema.LINK_FIELDS[2]
            found.append(schema.problem(prefix + 'summary', summary.expected, summary.example))
    return found


def stored_links(raw: object) -> list[dict]:
    if raw is None:
        return []
    require(isinstance(raw, list) and len(raw) <= LINK_LIMIT, f'links must be a list of up to {LINK_LIMIT} objects')
    links = []
    for item in raw:
        require(isinstance(item, dict), 'each link must be an object {target, when, summary}')
        target = string(item, 'target', required=True, limit=schema.TARGET_CHARS)
        link = {'target': target if link_kind(target) == 'other' else target.upper()}
        link.update({name: string(item, name) for name in ('when', 'summary') if item.get(name)})
        links.append(link)
    return links


def reference_exists(db: sqlite3.Connection, task_id: str | None, value: str) -> bool:
    kind = schema.reference_kind(value)
    if kind == 'ticket':
        return db.execute('SELECT 1 FROM tasks WHERE id=?', (value,)).fetchone() is not None
    if kind == 'document':
        return db.execute('SELECT 1 FROM documents WHERE id=?', (value.upper(),)).fetchone() is not None
    if kind == 'comment':
        return db.execute("SELECT 1 FROM events WHERE CAST(id AS TEXT)=? AND task_id IS ? AND kind='comment'",
                          (value.split(':', 1)[1], task_id)).fetchone() is not None
    if kind == 'release':
        return db.execute('SELECT 1 FROM live_releases WHERE release_id=?',
                          (value.split(':', 1)[1],)).fetchone() is not None
    return kind in ('commit', 'other')


def link_references(db: sqlite3.Connection, raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    targets = [(index, item['target']) for index, item in enumerate(raw)
               if isinstance(item, dict) and isinstance(item.get('target'), str)]
    return [schema.problem(f'links[{index}].target', f'an existing record; {target} does not exist', 'BENCH-2')
            for index, target in targets
            if link_kind(target) != 'other' and not reference_exists(db, None, target.upper())]


def comment_references(db: sqlite3.Connection, task_id: str, data: dict) -> list[dict]:
    found = link_references(db, data.get('links'))
    kind = data.get('type')
    for item in schema.COMMENT_SHAPES.get(kind, ()) if isinstance(kind, str) else ():
        value = data.get(item.name)
        missing = False
        if item.kind == schema.REFERENCE and isinstance(value, str) and schema.reference_kind(value.strip()):
            missing = not reference_exists(db, task_id, value.strip())
        elif item.kind == schema.COMMENT_ID and value not in (None, ''):
            missing = type(value) is not int or not reference_exists(db, task_id, f'comment:{value}')
        if missing:
            found.append(schema.problem(item.name, f'an existing record; {value} does not exist', item.example))
    return found


def status_problems(old: dict | None, data: dict) -> list[dict]:
    status = data.get('status')
    if not isinstance(status, str) or (old and status == old['status']):
        return []
    found = []
    allowed = schema.TRANSITIONS.get(old['status'], ()) if old else ()
    if old and status not in allowed:
        found.append(schema.problem('status', f"from {old['status']}, one of " + ', '.join(allowed), allowed[0]))
    merged = {**(old or {}), **data}
    if status == 'blocked' and not merged.get('blocker'):
        found.append(schema.problem('blocker', 'a typed blocker', {
            'cause': 'dependency', 'reason': 'Needs BENCH-2',
            'resolution': {'owner': 'agent', 'action': 'Resume', 'task_id': 'BENCH-2'}}))
    if status == 'done' and merged.get('work_type', 'planned') not in PROOF_EXEMPT_WORK_TYPES:
        result = merged.get('result')
        problems = proof_block_problems(result if isinstance(result, str) else '')
        if problems:
            found.append(schema.problem('result', 'text with a ## Proof block: ' + '; '.join(problems),
                                        '## Proof\\ncommit: 1a2b3c4'))
    return found


def commit_problems(data: dict) -> list[dict]:
    sha = data.get('last_commit_sha')
    if sha and not (isinstance(sha, str) and schema.SHA.fullmatch(sha)):
        return [schema.problem('last_commit_sha', '7 to 40 lowercase hex characters', '1a2b3c4')]
    return []


def prefixed(prefix: str, problems: list[dict]) -> list[dict]:
    return [{**item, 'field': prefix + item['field']} for item in problems]


def rejected_text(data: dict) -> str:
    kept = {name: value for name, value in data.items() if name not in NEVER_SAVED}
    return json.dumps(redact(kept), ensure_ascii=False)[:schema.REJECTED_CHARS]


def save_details(db: sqlite3.Connection, event: tuple[int, str | None], kind: str | None, parts: tuple) -> None:
    fields, links, conforms = parts
    statement = ('INSERT INTO comment_details(event_id,task_id,type,fields,links,schema_version,conforms) '
                 'VALUES(?,?,?,?,?,?,?)')
    row = (*event, kind, json.dumps(fields), json.dumps(links), schema.SCHEMA_VERSION)
    try:
        db.execute(statement, (*row, int(conforms)))
    except sqlite3.IntegrityError:
        db.execute(statement, (*row, 0))


def recorded_field(name: str) -> str:
    return redact(name) if FIELD_PATH.fullmatch(name) else UNNAMED_FIELD


def warning_record(task_id: str | None, operation: str, problems: list[dict]) -> str:
    kept = [{'field': recorded_field(item['field']),
             'expected': redact(item['expected'][:WARNING_SCAN_CHARS])[:WARNING_CHARS]}
            for item in problems[:WARNING_LIMIT]]
    record = {'task_id': task_id, 'operation': operation, 'warnings': kept, 'warning_count': len(problems)}
    return json.dumps(record, ensure_ascii=False)


def refusal(problems: list[dict], saved: int) -> Problem:
    return Problem(
        400,
        f'Refused by the ticket schema: {schema.describe(problems)}. Your text is saved as activity entry {saved}. '
        f'To change the schema, {schema.CHANGE_ROUTE}.',
        'schema',
        {'errors': problems, 'saved_activity_id': saved, 'propose_change': schema.CHANGE_ROUTE},
    )


def warned(result: dict, problems: list[dict]) -> dict:
    if problems:
        result['schema_warnings'] = problems
        result['propose_change'] = schema.CHANGE_ROUTE
    return result


@dataclass(frozen=True)
class CommentEntry:
    kind: str | None
    text: str
    fields: dict
    links: list


def as_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else json.dumps(value)


def render_typed(kind: str, fields: dict, actor: str) -> str:
    heading = kind.capitalize()
    if kind == 'decision' and actor != HUMAN_ACTOR:
        heading = f'Reported by {actor}'
    lines = [f"{name.replace('_', ' ').capitalize()}: {value}" for name, value in fields.items() if name != 'replaces']
    return '\n'.join([heading, *lines])


def parse_comment(data: dict, actor: str) -> CommentEntry:
    body = string(data, 'body')
    links = stored_links(data.get('links'))
    kind = data.get('type') if data.get('type') in schema.COMMENT_TYPES else None
    if kind is None:
        require(body, 'body is required')
        return CommentEntry(None, body, {}, links)
    shape = schema.ACTIVITY_FIELDS if kind == schema.ACTIVITY else schema.COMMENT_SHAPES[kind]
    fields = {item.name: data[item.name] if item.kind == schema.COMMENT_ID else as_text(data[item.name])
              for item in shape if data.get(item.name) not in (None, '')}
    require(all(type(fields[item.name]) is int for item in shape
                if item.kind == schema.COMMENT_ID and item.name in fields), 'replaces must be an integer comment id')
    require(fields or body, 'send the fields of this type')
    if kind == schema.ACTIVITY:
        require(fields.get('kind') != schema.REJECTED_WRITE, 'rejected_write entries are written by Workbench only')
        return CommentEntry(kind, '\n'.join(part for part in (fields.get('text'), body) if part), fields, links)
    text = '\n'.join(part for part in (render_typed(kind, fields, actor), body) if part)
    return CommentEntry(kind, text, fields, links)


def comment_details(db: sqlite3.Connection, task_id: str) -> dict[int, dict]:
    return {row['event_id']: {'type': row['type'], 'fields': json.loads(row['fields']),
                              'links': json.loads(row['links']), 'conforms': row['conforms']}
            for row in db.execute('SELECT * FROM comment_details WHERE task_id=?', (task_id,))}


def state_of(task: dict) -> str:
    status = task['status']
    if status in STATE_DONE:
        return status
    owner = ((task.get('blocker') or {}).get('resolution') or {}).get('owner')
    if status == 'review' or (status == 'blocked' and owner in USER_OWNERS):
        return 'needs_you'
    if status == 'in_progress':
        return status
    if status == 'ready' and task.get('priority') == PARKED_PRIORITY:
        return 'parked'
    if status == 'ready' and not task.get('blocked_by'):
        return status
    return 'blocked'


def derived_wait(task: dict) -> str:
    if task['status'] == 'blocked':
        resolution = (task.get('blocker') or {}).get('resolution') or {}
        return resolution.get('task_id') or resolution.get('user_action') or resolution.get('action') or ''
    if task['status'] == 'review':
        return 'human review'
    if task['status'] == 'needs_spec':
        return 'spec'
    if task['status'] == 'ready' and task.get('blocked_by'):
        return ', '.join(task['blocked_by'])
    return ''


def current_mark(db: sqlite3.Connection, task_id: str) -> int:
    row = db.execute('SELECT mark FROM status_marks WHERE task_id=?', (task_id,)).fetchone()
    return row[0] if row else 0


def write_now(db: sqlite3.Connection, task_id: str, data: dict, actor: str) -> None:
    values = {name: as_text(data[name]) if data.get(name) not in (None, '') else '' for name in schema.NOW_NAMES}
    if not any(values.values()):
        return
    conforms = all(len(value) <= schema.NOW_CHARS for value in values.values())
    db.execute('INSERT INTO ticket_now(task_id,next,waiting_for,author,at,mark,conforms) VALUES(?,?,?,?,?,?,?)',
               (task_id, values['next'], values['waiting_for'], actor, time.time(), current_mark(db, task_id),
                int(conforms)))


def now_block(db: sqlite3.Connection, task: dict) -> dict:
    block = {'state': state_of(task), **progress.stage(db, task)}
    if 'stage_from' in block:
        block['stage_from'] = [{**fact, 'at': iso_day(fact['at'])} for fact in block['stage_from']]
    row = db.execute('SELECT * FROM ticket_now WHERE task_id=? ORDER BY id DESC LIMIT 1', (task['id'],)).fetchone()
    if row is not None and row['mark'] == current_mark(db, task['id']):
        block.update({name: row[name] for name in schema.NOW_NAMES if row[name]})
    if 'waiting_for' not in block and derived_wait(task):
        block['waiting_for'] = derived_wait(task)
    if row is not None and row['mark'] == current_mark(db, task['id']):
        block.update(by=row['author'], at=iso_day(row['at']))
    return block


def linked_task(db: sqlite3.Connection, task_id: str) -> dict | None:
    row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
    if row is None:
        return None
    task = dict(row)
    task['blocker'] = json.loads(task['blocker']) if task.get('blocker') else None
    task['blocked_by'] = [r[0] for r in db.execute(
        "SELECT d.depends_on FROM dependencies d JOIN tasks t ON t.id=d.depends_on WHERE d.task_id=? "
        "AND t.status NOT IN ('done','cancelled') ORDER BY d.depends_on", (task_id,))]
    return task


def first_paragraph(content: str) -> str:
    for block in re.split(r'\n\s*\n', content):
        lines = [line for line in block.strip().splitlines() if not line.startswith('#')]
        if lines:
            return ' '.join(lines)
    return ''


def resolved_link(db: sqlite3.Connection, link: dict) -> dict:
    target = link['target']
    found = {'target': target, 'summary': link.get('summary') or ''}
    size = 0
    kind = link_kind(target)
    task = linked_task(db, target) if kind == 'ticket' else None
    row = db.execute('SELECT title,content,status FROM documents WHERE id=?', (target,)).fetchone() \
        if kind == 'document' else None
    if task is not None:
        found.update(summary=task['title'], state=state_of(task))
        size = sum(len(task.get(name) or '') for name in ('description', 'acceptance', 'context', 'result'))
    if row is not None:
        opening = first_paragraph(row['content'])
        found['summary'] = f"{row['title']}: {opening}" if opening else row['title']
        found['status'] = row['status']
        size = len(row['content'])
    found['summary'] = clip(found['summary'], schema.LINK_CHARS)
    if link.get('when'):
        found['when'] = clip(link['when'], schema.LINK_CHARS)
    if size:
        found['tokens'] = max(1, size // CHARS_PER_TOKEN)
    order = ('target', 'state', 'status', 'summary', 'when', 'tokens')
    return {name: found[name] for name in order if found.get(name)}


def parse_inferred(raw: object) -> list[tuple[str, str]]:
    require(isinstance(raw, list) and all(isinstance(item, dict) and set(item) == {'id', 'reason'} for item in raw),
            'inferred_dependencies must be a list of {id, reason}')
    return [(string(item, 'id', required=True).upper(),
             string(item, 'reason', required=True, limit=schema.INFERRED_CHARS)) for item in raw]


def label_inferred(db: sqlite3.Connection, old: dict, raw: object, actor: str) -> None:
    labelled = {edge['id'] for edge in inferred_edges(db, old['id'])}
    for depends_on, reason in parse_inferred(raw):
        edge = db.execute('SELECT 1 FROM dependencies WHERE task_id=? AND depends_on=?',
                          (old['id'], depends_on)).fetchone()
        require(edge, f'{depends_on} is not in depends_on, so it cannot be labelled inferred')
        require(depends_on not in old['depends_on'] or depends_on in labelled,
                f'{depends_on} is already a declared dependency; only a newly added one can be labelled inferred')
        declare_dependency(db, old['id'], depends_on)
        db.execute('INSERT INTO inferred_dependencies(task_id,depends_on,reason,author,at) VALUES(?,?,?,?,?)',
                   (old['id'], depends_on, reason, actor, time.time()))


def inferred_edges(db: sqlite3.Connection, task_id: str) -> list[dict]:
    return [{'id': row['depends_on'], 'reason': row['reason'], 'by': row['author']} for row in db.execute(
        'SELECT * FROM inferred_dependencies WHERE task_id=? ORDER BY depends_on', (task_id,))]


def declare_dependency(db: sqlite3.Connection, task_id: str, depends_on: str) -> None:
    db.execute('DELETE FROM inferred_dependencies WHERE task_id=? AND depends_on=?', (task_id, depends_on))
