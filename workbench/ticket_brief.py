import json
import sqlite3
from dataclasses import dataclass, field

from workbench import backlinks, ticket_format
from workbench import ticket_schema as schema
from workbench.blockers import iso_time
from workbench.boardroom import task_decisions
from workbench.review_reasons import HUMAN_ACTOR
from workbench.ticket_format import iso_day

BUDGET_CHARS = 6000
SCALES = (1.0, 0.65, 0.4, 0.25, 0.12)
SECTION_CHARS = {'goal': 1200, 'done_when': 1200, 'context': 700, 'result': 600}
ENTRY_CHARS = 300
LEGACY_CHARS = 400
ROW_LIMITS = {'links': 8, 'decisions': 4, 'findings': 5, 'notes': 5, 'linked_from': 5}
LEGACY_COMMENTS = 5
FINISHED = ('done', 'cancelled')
COMMENT_KINDS = ('comment', schema.ACTIVITY)
ARGUMENT_VALUES = {'full': True, 'comments': 'all', 'events': 'full'}
REVIEW_OUTCOMES = {'approve': 'approved', 'reject': 'rejected', 'request_changes': 'changes_requested',
                   'answer': 'answered'}


@dataclass(frozen=True)
class ReadOptions:
    comments: str = 'recent'
    events: str = ''
    full: bool = False


@dataclass
class View:
    db: sqlite3.Connection
    task: dict
    options: ReadOptions
    scale: float
    linked_from: list
    omitted: dict = field(default_factory=dict)

    def omit(self, what: str, size: tuple[str, int], argument: str) -> None:
        unit, amount = size
        if amount:
            entry = self.omitted.setdefault(
                what, {'what': what, unit: 0, 'args': {argument: ARGUMENT_VALUES[argument]}})
            entry[unit] = entry.get(unit, 0) + amount

    def text(self, value: str, limit: int, what: str) -> str:
        cap = int(limit * self.scale)
        if self.options.full or len(value) <= cap:
            return value
        self.omit(what, ('chars', len(value) - cap), 'full')
        return value[:cap].rstrip() + '…'

    def now_text(self, value: str) -> str:
        if self.options.full or len(value) <= schema.NOW_CHARS:
            return value
        self.omit('now', ('chars', len(value) - schema.NOW_CHARS), 'full')
        return value[:schema.NOW_CHARS].rstrip() + '…'

    def nested(self, value: object, limit: int, what: str) -> object:
        if isinstance(value, str):
            return self.text(value, limit, what)
        if isinstance(value, list):
            return [self.nested(item, limit, what) for item in value]
        if isinstance(value, dict):
            return {key: self.nested(item, limit, what) for key, item in value.items()}
        return value

    def rows(self, name: str, items: list, limit: int = 0) -> list:
        limit = limit or ROW_LIMITS[name]
        if self.options.full:
            return items
        self.omit(name, ('count', max(0, len(items) - limit)), 'full')
        return items[-limit:]


def filled(values: dict) -> dict:
    return {key: value for key, value in values.items() if value not in (None, '', [], {})}


def web_decisions(db: sqlite3.Connection, task_id: str) -> list[dict]:
    rows = db.execute("SELECT id,body,created_at FROM events WHERE task_id=? AND kind='review_decided' AND actor=?",
                      (task_id, HUMAN_ACTOR))
    found = []
    for row in rows:
        body = json.loads(row['body'])
        found.append({'source': 'ticket_review', 'ref': row['id'], 'outcome': REVIEW_OUTCOMES[body['action']],
                      'feedback': body.get('feedback'), 'at': row['created_at']})
    reviews = db.execute(
        'SELECT r.action,r.feedback,r.created_at,r.answers,r.revision,d.id,v.title,'
        '(SELECT s.request FROM document_reviews s WHERE s.document_id=r.document_id AND s.revision=r.revision '
        "AND s.action='submit' AND s.id<r.id ORDER BY s.id DESC LIMIT 1) AS request "
        'FROM document_reviews r JOIN documents d ON d.id=r.document_id '
        'JOIN document_revisions v ON v.document_id=r.document_id AND v.revision=r.revision '
        "WHERE d.task_id=? AND r.actor=? AND r.action IN ('approve','reject','request_changes','answer')",
        (task_id, HUMAN_ACTOR))
    found.extend({'source': 'document_review', 'ref': row['id'], 'revision': row['revision'], 'what': row['title'],
                  'outcome': REVIEW_OUTCOMES[row['action']], 'answers': labelled_answers(row),
                  'feedback': row['feedback'], 'at': row['created_at']}
                 for row in reviews)
    return found


def labelled_answers(row: sqlite3.Row) -> list[dict]:
    questions = {item['id']: item for item in json.loads(row['request'] or '{}').get('questions', [])}
    found = []
    for answer in json.loads(row['answers'] or '[]'):
        question = questions.get(answer['question_id'], {})
        labels = {option['id']: option['label'] for option in question.get('options', [])}
        found.append(filled({
            'question': question.get('prompt') or answer['question_id'],
            'chosen': [labels.get(key, key) for key in answer.get('option_ids', [])],
            'note': answer.get('note'),
        }))
    return found


def kevin_decisions(view: View) -> list[dict]:
    recorded = [{'source': 'ticket_decision', 'ref': item['id'], 'what': item['what'], 'outcome': item['outcome'],
                 'at': item['created_at']} for item in task_decisions(view.db, view.task['id'])]
    ordered = sorted(recorded + web_decisions(view.db, view.task['id']), key=lambda item: item['at'])
    return [filled({
        'source': item['source'], 'ref': item['ref'], 'revision': item.get('revision'),
        'what': view.text(item.get('what') or '', ENTRY_CHARS, 'decisions'), 'outcome': item['outcome'],
        'answers': view.nested(item.get('answers'), ENTRY_CHARS, 'decisions'),
        'feedback': view.text(item.get('feedback') or '', ENTRY_CHARS, 'decisions'), 'at': iso_day(item['at']),
    }) for item in view.rows('decisions', ordered)]


def open_question(view: View) -> dict:
    task = view.task
    blocker = task.get('blocker') or {}
    stored = {**blocker, **(blocker.get('resolution') or {})}
    stored.pop('resolution', None)
    if stored.get('check_after'):
        stored['check_after'] = iso_time(stored['check_after'])
    leading = ('cause', 'owner', 'reason')
    values = {name: stored.get(name) for name in (*leading, *stored)}
    values['review_reason'] = task.get('review_reason') if task['status'] == 'review' else None
    values['question'] = task.get('review_question')
    values['waiting'] = task.get('waiting') if task['status'] == 'waiting_for_results' else None
    return filled(view.nested(values, ENTRY_CHARS, 'open_question'))


def unrepeated(question: dict, now: dict) -> dict:
    return {key: value for key, value in question.items() if value != now.get('waiting_for')}


def link_rows(view: View, attached: list[dict]) -> list[dict]:
    links = list(view.task.get('links') or [])
    named = {link['target'] for link in links}
    links += [{'target': doc['id']} for doc in attached if doc['id'] not in named]
    kept = links if view.options.full else links[:ROW_LIMITS['links']]
    view.omit('links', ('count', len(links) - len(kept)), 'full')
    return [ticket_format.resolved_link(view.db, link) for link in kept]


def backlink_sources(db: sqlite3.Connection, task: dict) -> list:
    forward = {link['target'] for link in task.get('links') or []} | {doc['id'] for doc in task['documents']}
    return backlinks.sources(db, task['id'], forward)


def backlink_rows(view: View) -> list[dict]:
    limit = max(1, int(ROW_LIMITS['linked_from'] * view.scale))
    return [backlinks.backlink(view.db, source) for source in view.rows('linked_from', view.linked_from, limit)]


def comment_entry(view: View, row: dict, detail: dict | None, limit: int) -> dict:
    detail = detail or {}
    kind = detail.get('type')
    reported = kind == 'decision' and row['actor'] != HUMAN_ACTOR
    entry = {'id': row['id'], 'reported_by' if reported else 'author': row['actor'],
             'at': iso_day(row['created_at']), 'type': kind}
    what = 'comment_text'
    fields = detail.get('fields') or {}
    if fields:
        entry.update({name: view.text(value, limit, what) if isinstance(value, str) else value
                      for name, value in fields.items()})
    else:
        entry['text'] = view.text(row['body'], limit, what)
    entry['links'] = [ticket_format.resolved_link(view.db, link) for link in detail.get('links') or []]
    return filled(entry)


def typed_sections(view: View, comments: list[dict], details: dict) -> tuple[dict, set[int]]:
    of_type = {name: [row for row in comments if (details.get(row['id']) or {}).get('type') == name]
               for name in schema.COMMENT_SHAPES}
    named = [details[row['id']]['fields'].get('replaces') for row in of_type['finding']]
    replaced = {item for item in named if type(item) is int}
    findings = view.rows('findings', [row for row in of_type['finding'] if row['id'] not in replaced])
    handoff = of_type['handoff'][-1:]
    verdicts = [row for row in of_type['review'] if details[row['id']]['fields'].get('verdict') in schema.VERDICTS]
    failing = [row for row in verdicts[-1:] if details[row['id']]['fields']['verdict'] == 'fail']
    since = handoff[0]['id'] if handoff else 0
    notes = view.rows('notes', [row for row in of_type['note'] if row['id'] > since])

    def entries(rows: list[dict]) -> list[dict]:
        return [comment_entry(view, row, details.get(row['id']), ENTRY_CHARS) for row in rows]

    shown = {row['id'] for row in (*findings, *handoff, *failing, *notes)}
    return {'findings': entries(findings), 'handoff': entries(handoff), 'failed_review': entries(failing),
            'notes': entries(notes)}, shown


def comment_sections(view: View) -> dict:
    rows = [row for row in view.task['events'] if row['kind'] in COMMENT_KINDS]
    details = ticket_format.comment_details(view.db, view.task['id'])
    if view.options.comments == 'all':
        return {'comments': [comment_entry(view, row, details.get(row['id']), LEGACY_CHARS) for row in rows]}
    comments = [row for row in rows if row['kind'] == 'comment']
    typed = any((details.get(row['id']) or {}).get('type') in schema.COMMENT_SHAPES for row in comments)
    sections, shown = typed_sections(view, comments, details)
    recent = set() if typed else {row['id'] for row in comments[-LEGACY_COMMENTS:]}
    plain = [row for row in comments
             if row['id'] not in shown and (row['id'] in recent or row['actor'] == HUMAN_ACTOR)]
    sections['comments'] = [comment_entry(view, row, details.get(row['id']), LEGACY_CHARS) for row in plain]
    shown |= {row['id'] for row in plain}
    view.omit('comments', ('count', len(comments) - len(shown)), 'comments')
    view.omit('activity', ('count', len(rows) - len(comments)), 'comments')
    return sections


def dependency_rows(view: View) -> list[dict]:
    inferred = {edge['id']: edge for edge in ticket_format.inferred_edges(view.db, view.task['id'])}
    rows = []
    for key in view.task['depends_on']:
        row = {'id': key, 'done': key not in view.task['blocked_by']}
        if key in inferred:
            row['inferred'] = view.text(inferred[key]['reason'], ENTRY_CHARS, 'depends_on')
        rows.append(row)
    return rows


def metadata(view: View, state: str) -> dict:
    task = view.task
    active = task['status'] not in FINISHED
    receipt = task.get('delivery_receipt') or {}
    checkpoint = task.get('checkpoint') or {}
    return filled({
        'status': task['status'] if task['status'] != state else None,
        'priority': task['priority'],
        'work_type': task['work_type'] if task['work_type'] != 'planned' else None,
        'labels': task['labels'],
        'held_for_human': task['held_for_human'],
        'work_category': task.get('work_category'),
        'claim_owner': task['claim_owner'] if task.get('claim_active') else None,
        'claim_owner_authenticated': task['claim_owner_authenticated'] if task.get('claim_active') else None,
        'parent_id': task.get('parent_id'),
        'milestone_id': task.get('effective_milestone_id'),
        'open_subtickets': [child['id'] for child in task['children'] if child['status'] not in FINISHED],
        'depends_on': dependency_rows(view),
        'dispatch_hold': task.get('dispatch_hold'),
        'checkpoint': filled({name: view.text(value, ENTRY_CHARS, 'checkpoint')
                              for name, value in checkpoint.items()}) if active else None,
        'delivery': filled({name: receipt.get(name) for name in ('commit_sha', 'health_status', 'live_url')})
        if active else None,
    })


def event_rows(view: View) -> list[dict]:
    events = [row for row in view.task['events'] if row['kind'] not in COMMENT_KINDS]
    if view.options.events == 'full':
        return events
    if view.options.events:
        return [{name: row[name] for name in ('id', 'kind', 'actor', 'created_at')} for row in events]
    view.omit('events', ('count', len(events)), 'events')
    return []


def build(view: View) -> dict:
    task = view.task
    now = {key: view.now_text(value) if key in schema.NOW_NAMES else value for key, value in task['now'].items()}
    values = {
        'id': task['id'],
        'version': task['version'],
        'title': task['title'],
        'now': now,
        'goal': view.text(task['description'], SECTION_CHARS['goal'], 'goal'),
        'done_when': view.text(task['acceptance'], SECTION_CHARS['done_when'], 'done_when'),
        'context': view.text(task.get('context') or '', SECTION_CHARS['context'], 'context'),
        'links': link_rows(view, task['documents']),
        'linked_from': backlink_rows(view),
        'result': view.text(task['result'], SECTION_CHARS['result'], 'result'),
        'open_question': unrepeated(open_question(view), now),
        'decisions': kevin_decisions(view),
        **comment_sections(view),
        **metadata(view, now['state']),
        'events': event_rows(view),
    }
    values['omitted'] = list(view.omitted.values())
    return filled(values)


def render(db: sqlite3.Connection, task: dict, options: ReadOptions) -> dict:
    linked_from = backlink_sources(db, task)
    for scale in SCALES:
        result = build(View(db, task, options, scale, linked_from))
        if options.full or len(json.dumps(result)) <= BUDGET_CHARS:
            break
    return result
