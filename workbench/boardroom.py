import json
import re
import secrets
import sqlite3
import time
import unicodedata
from dataclasses import dataclass

from workbench.blockers import QUESTION_EFFECTS, QUESTION_KINDS, QUESTION_OPTION_CHARS, QUESTION_OPTIONS_LIMIT
from workbench.errors import Problem, require, require_choice
from workbench.permissions import EFFECTS as RULE_EFFECTS
from workbench.permissions import reads_as_mark, scoped_question

THREAD_KINDS = ('thread_open', 'thread_post', 'thread_close')
BOARDROOM_KINDS = ('decision', 'initiative', 'key_result', 'change', 'budget', 'role', 'ask', *THREAD_KINDS)
DEDICATED_KINDS = ('ask', 'ticket_decision', *THREAD_KINDS)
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
        require(outcome in [option['label'] for option in body['options']],
                'outcome must be one of the question options', 400)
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
QUESTION_TEXT_CHARS = 1000
QUESTION_OPTIONS_MINIMUM = 2
QUESTION_CONFIRM_WINDOW_SECONDS = 24 * 3600


QUESTION_NEXT_STEPS = ('done', 'agent')
QUESTION_DEFAULT_NEXT = 'agent'
PROCEED, DEFAULT_EFFECT = QUESTION_EFFECTS


UNSEEN_CATEGORIES = ('Cc', 'Cf', 'Cs', 'Co', 'Cn')
UNSEEN_CODEPOINTS = frozenset((
    0x34F, 0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0,
    *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0),
))


def plain_text(value: object) -> str:
    if not isinstance(value, str):
        return ''
    folded = ' '.join(unicodedata.normalize('NFKC', value).split())
    seen = (char for char in folded
            if unicodedata.category(char) not in UNSEEN_CATEGORIES and ord(char) not in UNSEEN_CODEPOINTS)
    return ' '.join(''.join(seen).split())


def validate_option(option: object) -> dict:
    require(isinstance(option, dict) and set(option) <= {'label', 'next', 'effect', 'rule'},
            'question option must be an object')
    label = plain_text(option.get('label'))
    require(
        0 < len(label) <= QUESTION_OPTION_CHARS,
        f'question option label must be text of up to {QUESTION_OPTION_CHARS} characters',
    )
    require(not reads_as_mark(label), 'a question option label cannot start with Always allow or Never allow')
    next_step = option.get('next', QUESTION_DEFAULT_NEXT)
    require(next_step in QUESTION_NEXT_STEPS, 'question option next must be done or agent')
    effect = option.get('effect', DEFAULT_EFFECT)
    require(effect in QUESTION_EFFECTS, 'question option effect must be proceed or refuse')
    checked = {'label': label, 'next': next_step, 'effect': effect}
    return checked if 'rule' not in option else with_rule(checked, option['rule'])


def with_rule(option: dict, rule: object) -> dict:
    require_choice(rule, RULE_EFFECTS, 'question option rule')
    proceeds = option['effect'] == PROCEED and not reads_as_refusal(option['label'])
    require(proceeds if rule == 'allow' else option['effect'] == DEFAULT_EFFECT,
            'an allow rule goes on an option that proceeds, and a deny rule on one that refuses')
    return {**option, 'rule': rule}


REFUSAL_OPENING = re.compile(r"^\W*(no|don['’]?t|do not|stop|drop|cancel|wait|decline|never|not)\b", re.IGNORECASE)


def reads_as_refusal(outcome: str) -> bool:
    return REFUSAL_OPENING.search(plain_text(outcome)) is not None


def answer_effect(question: dict, outcome: str) -> str:
    chosen = (option.get('effect') for option in question['options'] if option['label'] == outcome)
    proceeds = next(chosen, None) == PROCEED and not reads_as_refusal(outcome)
    return PROCEED if proceeds else DEFAULT_EFFECT


def states_effects(question: dict) -> bool:
    return any('effect' in option for option in question['options'])


def answer_holds_ticket(question: dict, outcome: str) -> bool:
    if states_effects(question):
        return answer_effect(question, outcome) != PROCEED
    return reads_as_refusal(outcome)


def answer_line(effect: str, outcome: str) -> str:
    result = 'goes ahead' if effect == PROCEED else 'holds the ticket'
    return f'Kevin answered, {result}: {outcome}'


def require_once_beside_allow(options: list[dict]) -> None:
    once = any('rule' not in option and option['effect'] == PROCEED and not reads_as_refusal(option['label'])
               for option in options)
    require(once or all(option.get('rule') != 'allow' for option in options),
            'an allow rule needs a second option that proceeds once, with no rule')


def validate_question(body: dict) -> dict:
    for field in QUESTION_TEXT_FIELDS:
        value = plain_text(body.get(field)) if field == 'recommendation' else body.get(field)
        require(isinstance(value, str) and 0 < len(value.strip()) <= QUESTION_TEXT_CHARS,
                f'question.{field} must be text of up to {QUESTION_TEXT_CHARS} characters')
    kind = body.get('kind')
    require(kind in QUESTION_KINDS, 'question.kind must be one of ' + ', '.join(QUESTION_KINDS))
    task_id = body.get('task_id')
    require(isinstance(task_id, str) and task_id.strip() != '', 'question.task_id must name the ticket')
    options = body.get('options')
    require(
        isinstance(options, list) and QUESTION_OPTIONS_MINIMUM <= len(options) <= QUESTION_OPTIONS_LIMIT,
        f'question.options must be {QUESTION_OPTIONS_MINIMUM} to {QUESTION_OPTIONS_LIMIT} option objects',
    )
    checked = [validate_option(option) for option in options]
    require(len({option['label'].casefold() for option in checked}) == len(checked),
            'question option labels must differ')
    recommendation = plain_text(body['recommendation'])
    require(
        kind != LAPSING_KIND or recommendation in [option['label'] for option in checked],
        'a product_direction question must recommend one of its option labels',
    )
    require_once_beside_allow(checked)
    return scoped_question({
        'what': body['what'].strip(),
        'why': body['why'].strip(),
        'recommendation': recommendation,
        'kind': kind,
        'task_id': task_id.strip().upper(),
        'options': checked,
    }, body)


def require_filing_claim(db: sqlite3.Connection, task_id: str, claim_token: str, now: float) -> str:
    row = db.execute(
        'SELECT claim_token, claim_until, claim_owner FROM tasks WHERE id = ?', (task_id.strip().upper(),),
    ).fetchone()
    require(row is not None, f'Ticket {task_id} not found', 404)
    held = bool(row['claim_token']) and bool(claim_token) and secrets.compare_digest(
        row['claim_token'].encode(), claim_token.encode(),
    )
    require(held and (row['claim_until'] or 0) > now, 'Filing a question needs an active claim on its ticket', 403)
    return row['claim_owner'] or ''


def file_question(db: sqlite3.Connection, question: dict, actor: str, filer: dict) -> dict:
    record_id = insert_record(
        db, 'ask', None,
        {**question, 'question': True, 'version': 1, 'deadline': None, 'default_action': ''},
        actor,
    )
    insert_record(db, 'ask_filer', record_id, filer, actor)
    row = db.execute('SELECT * FROM boardroom_records WHERE id = ?', (record_id,)).fetchone()
    return record_view(row)


def filer_identity(db: sqlite3.Connection, ask_id: str) -> dict:
    row = db.execute(
        "SELECT body FROM boardroom_records WHERE kind = 'ask_filer' AND subject_key = ?", (ask_id,),
    ).fetchone()
    return json.loads(row['body']) if row is not None else {'token_id': '', 'agent': ''}


@dataclass(frozen=True)
class Confirmer:
    token_id: str
    agent: str
    actor: str


def agent_family(agent: str) -> str:
    return agent.strip().casefold().split('-', 1)[0]


def usable_agent_name(agent: str) -> bool:
    return agent_family(agent) not in ('', 'unknown')


def same_agent_family(first: str, second: str) -> bool:
    family = agent_family(first)
    return family in ('', 'unknown') or agent_family(second) in ('', 'unknown') or family == agent_family(second)


def confirm_question(db: sqlite3.Connection, ask_id: str, data: dict, confirmer: Confirmer) -> dict:
    row = live_ask_row(db, ask_id)
    body = json.loads(row['body'])
    require(is_question(body), f'Ask {ask_id} is not a question', 409)
    require(row['status'] == 'live', f'Question {ask_id} was withdrawn', 409)
    require(not ask_is_resolved(db, record_view(row)), f'Question {ask_id} is already answered', 409)
    require(confirmer.token_id != '', 'A question is confirmed only with a bearer token', 403)
    filer = filer_identity(db, ask_id)
    require(confirmer.token_id != filer['token_id'], 'The token that filed a question cannot confirm it', 403)
    require(not same_agent_family(confirmer.agent, filer['agent']) and confirmer.actor != row['created_by'],
            'An agent cannot confirm its own question', 403)
    require(not any(same_agent_family(confirmer.agent, owner) for owner in filer.get('claim_owners', [])),
            'An agent that held the ticket cannot confirm its question', 403)
    version = data.get('version')
    require(isinstance(version, int) and not isinstance(version, bool), 'version must be an integer', 400)
    require(version == body['version'], f'Question {ask_id} version {version} is stale; reload and try again', 409)
    decision = data.get('decision')
    require(decision in QUESTION_CONFIRM_DECISIONS, 'decision must be confirm or decline')
    reason = data.get('reason')
    require(isinstance(reason, str) and 0 < len(reason.strip()) <= QUESTION_REASON_CHARS,
            f'reason is required (up to {QUESTION_REASON_CHARS} characters)')
    confirmation = {'ask': ask_id, 'version': version, 'decision': decision, 'reason': reason.strip(),
                    'confirmer_token_id': confirmer.token_id, 'confirmer_agent': confirmer.agent}
    existing = db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind = 'ask_confirmation' AND subject_key = ?", (ask_id,),
    ).fetchone()
    require(existing is None, f'Question {ask_id} was already decided', 409)
    record_id = insert_record(db, 'ask_confirmation', ask_id, confirmation, confirmer.actor)
    return record_view(db.execute('SELECT * FROM boardroom_records WHERE id = ?', (record_id,)).fetchone())


OPEN_QUESTION_SQL = """r.kind='ask' AND r.status='live' AND json_extract(r.body,'$.question')=1
    AND NOT EXISTS (SELECT 1 FROM boardroom_records x WHERE x.kind='ask_resolution' AND x.subject_key=r.id||'@v1')
    AND NOT EXISTS (SELECT 1 FROM boardroom_records c WHERE c.kind='ask_confirmation' AND c.subject_key=r.id
        AND json_extract(c.body,'$.decision')='decline')"""


def not_open_question_sql(task_ref: str) -> str:
    return (f"{task_ref} NOT IN (SELECT json_extract(r.body,'$.task_id') FROM boardroom_records r "
            f"WHERE {OPEN_QUESTION_SQL} AND json_extract(r.body,'$.task_id') IS NOT NULL)")


def open_question_id(db: sqlite3.Connection, task_id: str) -> str | None:
    row = db.execute(
        f"SELECT r.id FROM boardroom_records r WHERE {OPEN_QUESTION_SQL} "
        "AND json_extract(r.body,'$.task_id')=? ORDER BY r.id LIMIT 1",
        (task_id.strip().upper(),),
    ).fetchone()
    return row['id'] if row is not None else None


WITHDRAW_RECENT_SECONDS = 7 * 24 * 3600
UNCONFIRMED_WITHDRAW_SECONDS = 24 * 3600


def question_is_decided(db: sqlite3.Connection, ask_id: str) -> bool:
    return db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind = 'ask_confirmation' AND subject_key = ?", (ask_id,),
    ).fetchone() is not None


def question_is_declined(db: sqlite3.Connection, ask_id: str) -> bool:
    return db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind = 'ask_confirmation' AND subject_key = ? "
        "AND json_extract(body,'$.decision') = 'decline'",
        (ask_id,),
    ).fetchone() is not None


def withdraw_question_record(db: sqlite3.Connection, ask_id: str, actor: str, reason: str) -> str:
    row = live_ask_row(db, ask_id)
    body = json.loads(row['body'])
    require(is_question(body), f'Ask {ask_id} is not a question', 409)
    require(row['status'] == 'live', f'Question {ask_id} is already withdrawn or closed', 409)
    require(not ask_is_resolved(db, record_view(row)), f'Question {ask_id} is already answered', 409)
    require(not question_is_declined(db, ask_id), f'Question {ask_id} was declined', 409)
    db.execute("UPDATE boardroom_records SET status = 'withdrawn' WHERE id = ?", (ask_id,))
    insert_record(db, 'ask_withdrawal', ask_id, {'reason': reason}, actor)
    return body['task_id']


def normalised_text(value: str) -> str:
    return ' '.join(value.split()).casefold().strip(' .,;:!?')


def question_closed_at(db: sqlite3.Connection, ask_id: str) -> float | None:
    row = db.execute(
        """SELECT max(t) AS closed FROM (
            SELECT created_at AS t FROM boardroom_records WHERE kind = 'ask_withdrawal' AND subject_key = ?
            UNION ALL
            SELECT created_at FROM boardroom_records WHERE kind = 'ask_confirmation' AND subject_key = ?
                AND json_extract(body,'$.decision') = 'decline'
            UNION ALL
            SELECT created_at FROM boardroom_records WHERE kind = 'ask_resolution' AND subject_key = ? || '@v1'
        )""",
        (ask_id, ask_id, ask_id),
    ).fetchone()
    return row['closed'] if row is not None else None


def recently_withdrawn_same_question(db: sqlite3.Connection, body: dict, now: float) -> bool:
    rows = db.execute(
        """SELECT id, body FROM boardroom_records WHERE kind = 'ask'
        AND json_extract(body,'$.question') = 1 AND json_extract(body,'$.task_id') = ?""",
        (body['task_id'],),
    ).fetchall()
    wanted = (normalised_text(body['what']), normalised_text(body['why']))
    for row in rows:
        previous = json.loads(row['body'])
        if (normalised_text(previous['what']), normalised_text(previous['why'])) != wanted:
            continue
        closed = question_closed_at(db, row['id'])
        if closed is not None and closed >= now - WITHDRAW_RECENT_SECONDS:
            return True
    return False


def ticket_waits_on_question(db: sqlite3.Connection, task_id: str, ask_id: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM tasks WHERE id=? AND status='blocked' AND json_extract(blocker, '$.reason') = ?",
        (task_id, f'Waiting on Kevin: {ask_id}'),
    ).fetchone()
    return row is not None


DECISION_TEXT_CHARS = 500
DECISION_OUTCOME_CHARS = 200


def validate_decision(body: dict) -> dict:
    task_id = body.get('task_id')
    what = body.get('what')
    outcome = body.get('outcome')
    require(isinstance(task_id, str) and task_id.strip() != '', 'task_id is required', 400)
    require(isinstance(what, str) and 0 < len(what.strip()) <= DECISION_TEXT_CHARS,
            f'what is required (up to {DECISION_TEXT_CHARS} characters)', 400)
    require(isinstance(outcome, str) and 0 < len(outcome.strip()) <= DECISION_OUTCOME_CHARS,
            f'outcome is required (up to {DECISION_OUTCOME_CHARS} characters)', 400)
    closes = body.get('closes') is True
    return {'task_id': task_id.strip().upper(), 'what': what.strip(), 'outcome': outcome.strip(), 'closes': closes}


def record_decision(db: sqlite3.Connection, decision: dict, actor: str, source_ask: str | None) -> str:
    return insert_record(db, 'ticket_decision', None, {**decision, 'source_ask': source_ask}, actor)


def decision_recorded_for(db: sqlite3.Connection, ask_id: str) -> bool:
    return db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind = 'ticket_decision' AND json_extract(body,'$.source_ask') = ?",
        (ask_id,),
    ).fetchone() is not None


def matching_decision(db: sqlite3.Connection, task_id: str, what: str) -> dict | None:
    rows = db.execute(
        "SELECT body FROM boardroom_records WHERE kind = 'ticket_decision' AND json_extract(body,'$.task_id') = ?",
        (task_id,),
    ).fetchall()
    for row in rows:
        decision = json.loads(row['body'])
        if isinstance(decision.get('what'), str) and normalised_text(decision['what']) == normalised_text(what):
            return decision
    return None


def task_decisions(db: sqlite3.Connection, task_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT id, body, created_by, created_at FROM boardroom_records WHERE kind = 'ticket_decision' "
        "AND json_extract(body,'$.task_id') = ? ORDER BY created_at, id",
        (task_id,),
    ).fetchall()
    return [decision_view(row) for row in rows]


def decision_view(row: sqlite3.Row) -> dict:
    body = json.loads(row['body'])
    return {'id': row['id'], 'created_by': row['created_by'], 'created_at': row['created_at'],
            'what': body['what'], 'outcome': body['outcome'], 'task_id': body['task_id'],
            'closes': body.get('closes') is True,
            'effect': body.get('effect'),
            'source_ask': body.get('source_ask')}


def unconfirmed_question_ids(db: sqlite3.Connection, now: float) -> list[str]:
    rows = db.execute(
        """SELECT id, body FROM boardroom_records WHERE kind = 'ask' AND status = 'live'
        AND created_at <= ? ORDER BY created_at, id""",
        (now - UNCONFIRMED_WITHDRAW_SECONDS,),
    ).fetchall()
    return [
        row['id'] for row in rows
        if is_question(json.loads(row['body'])) and not question_is_decided(db, row['id'])
    ]


def pending_questions(db: sqlite3.Connection, now: float) -> list[dict]:
    rows = db.execute("SELECT * FROM boardroom_records WHERE kind = 'ask' AND status = 'live'").fetchall()
    items: list[dict] = []
    for row in rows:
        view = record_view(row)
        body = view['body']
        if not is_question(body):
            continue
        decided = db.execute(
            "SELECT 1 FROM boardroom_records WHERE kind = 'ask_confirmation' AND subject_key = ?", (view['id'],),
        ).fetchone()
        if decided is not None:
            continue
        items.append({
            'id': view['id'],
            'task_id': body['task_id'],
            'what': body['what'],
            'why': body['why'],
            'kind': body['kind'],
            'recommendation': body['recommendation'],
            'options': body['options'],
            'filed_at': view['created_at'],
            'overdue': now - view['created_at'] > QUESTION_CONFIRM_WINDOW_SECONDS,
        })
    return sorted(items, key=lambda item: item['filed_at'])


LAPSING_KIND = 'product_direction'
LAPSE_SECONDS = 3 * 24 * 3600


def confirmed_questions(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute("SELECT * FROM boardroom_records WHERE kind = 'ask' AND status = 'live'").fetchall()
    views = [record_view(row) for row in rows]
    return [view for view in views if is_question(view['body']) and question_is_open_for_answer(db, view)]


def shown_at(db: sqlite3.Connection, ask_id: str) -> float | None:
    row = db.execute(
        """SELECT min(created_at) AS shown FROM boardroom_records WHERE kind = 'ask_shown' AND subject_key = ?
        AND rowid > COALESCE((SELECT max(rowid) FROM boardroom_records
            WHERE kind = 'ask_hidden' AND subject_key = ?), 0)""",
        (ask_id, ask_id),
    ).fetchone()
    return row['shown']


def record_shown(db: sqlite3.Connection, asks: list[dict]) -> None:
    for view in asks:
        if is_question(view['body']) and shown_at(db, view['id']) is None:
            insert_record(db, 'ask_shown', view['id'], {'ask': view['id']}, 'system')


def restart_hidden_clocks(db: sqlite3.Connection, questions: list[dict]) -> None:
    for view in questions:
        if shown_at(db, view['id']) is not None:
            insert_record(db, 'ask_hidden', view['id'], {'ask': view['id']}, 'system')


def lapsed_questions(db: sqlite3.Connection, now: float) -> list[dict]:
    lapsed = []
    questions = confirmed_questions(db)
    head = next_question(questions)
    restart_hidden_clocks(db, [view for view in questions if view not in head])
    for view in head:
        shown = shown_at(db, view['id'])
        if view['body']['kind'] == LAPSING_KIND and shown is not None and now - shown >= LAPSE_SECONDS:
            lapsed.append(view)
    return lapsed


def answered_before(db: sqlite3.Connection, ask_id: str, version: int) -> bool:
    return db.execute(
        "SELECT 1 FROM boardroom_records WHERE kind = 'ask_resolution' AND subject_key = ?",
        (ask_resolution_key(ask_id, version),),
    ).fetchone() is not None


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
