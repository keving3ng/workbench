import difflib
import json
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass

from workbench import backlinks, incidents
from workbench.agent_close import waits_on_kevin
from workbench.digest import update_digest
from workbench.document_templates import template_hint
from workbench.errors import (
    Problem,
    ReopenRefused,
    page_numbers,
    require,
    require_choice,
    require_current_version,
    require_optional_choice,
    string,
)
from workbench.filters import require_known_reference
from workbench.kevin_hold import is_held
from workbench.kevin_list import waits_on_kevins_list
from workbench.paused import ACTIVE_PROJECT_SQL, TASK_VISIBLE_SQL, visible_document_sql, visible_task_sql
from workbench.planning import gating
from workbench.review_reasons import (
    ASIDE_DRAFTS_SQL,
    AWAITING_DECISION_SQL,
    HUMAN_ACTOR,
    LATE_DRAFTS_SQL,
    PROPOSAL_REVIEW,
    ROUTINE_DOCUMENT_KINDS,
    SECURITY_CLOSE,
    SENT_TO_KEVIN_SQL,
    SUPERSEDED_SUBMISSIONS_SQL,
    is_security_ticket,
    proposal_close_problems,
)
from workbench.role_memory import is_reserved_title
from workbench.search_index import index_search_item
from workbench.statuses import TERMINAL, StatusChange
from workbench.verified_done import AUTO_DONE_NOTE, human_hold_labels
from workbench.work_types import WORK_TYPES

KEPT_FEEDBACK_CHARS = 49000
MAX_SOURCE_JSON_CHARS = 10000
MIN_OPTIONS = 2

KINDS=('document','memory','proposal','research','decision',incidents.KIND)
DOCUMENT_STATES = ('published', 'draft', 'in_review', 'approved', 'answered', 'changes_requested', 'rejected')
DECISION_ACTIONS=('approve','reject','request_changes')
MAX_QUESTIONS,MAX_OPTIONS,MAX_PROMPT,MAX_LABEL,MAX_DESCRIPTION,MAX_NOTE=10,12,300,80,200,2000
ANSWER_ID=re.compile(r'^[a-z0-9][a-z0-9_-]{0,39}$')

ROUTINE_SUBMIT='routine_submit'
BULLPEN_AGENT='bullpen'
BULLPEN_AGENT_PREFIX='bullpen-'
SUBMIT_ACTIONS=('submit',ROUTINE_SUBMIT)

def is_bullpen_actor(actor: str) -> bool:
    name=actor.strip().casefold()
    return name==BULLPEN_AGENT or name.startswith(BULLPEN_AGENT_PREFIX)

def require_own_document_for_bullpen(actor: str, created_by: str) -> None:
    require(
        not is_bullpen_actor(actor) or created_by==actor,
        'Bullpen may change only the documents it created',
        403,
    )

def task_status_after(action: str, current: str) -> str:
    if action==ROUTINE_SUBMIT:
        return 'ready'
    if action=='submit':
        return 'review'
    if action=='request_changes':
        return 'ready'
    return current

def _text(value: object, name: str, limit: int, required: bool = True) -> str:
    if value is None and not required:
        return ''
    require(isinstance(value,str) and value.strip()!='',name+' is required')
    value=value.strip()
    require(len(value)<=limit,f'{name} must be at most {limit} characters')
    require('\n' not in value and '\r' not in value,name+' must be one line')
    return value

def _ident(value: object, name: str) -> str:
    require(
        isinstance(value, str) and ANSWER_ID.match(value) is not None,
        name + ' must be 1-40 lowercase letters, digits, "_" or "-"',
    )
    return value

def review_request(data: object) -> dict | None:
    if data is None:
        return None
    require(isinstance(data,dict),'decision must be an object')
    require(not set(data)-{'actions','questions'},'decision accepts only actions and questions')
    questions=data.get('questions',[])
    require(isinstance(questions,list),'decision.questions must be a list')
    require(len(questions)<=MAX_QUESTIONS,f'decision allows at most {MAX_QUESTIONS} questions')
    actions=data.get('actions',[] if questions else list(DECISION_ACTIONS))
    require(isinstance(actions, list), 'decision.actions must be a list')
    for action in actions:
        require_choice(action, DECISION_ACTIONS, 'decision action')
    require(len(set(actions))==len(actions),'decision.actions must not repeat')
    require(actions or questions,'decision needs at least one action or question so the reviewer can answer')
    clean=[]
    seen=set()
    for index,question in enumerate(questions,1):
        where=f'question {index}'
        require(isinstance(question,dict),where+' must be an object')
        require(
            not set(question) - {'id', 'prompt', 'type', 'options', 'recommended'},
            where + ' accepts only id, prompt, type, options and recommended',
        )
        qid=_ident(question.get('id'),where+' id')
        require(qid not in seen,'Question ids must be unique')
        seen.add(qid)
        kind=question.get('type','single')
        require_choice(kind, ('single', 'multiple'), where + ' type')
        options=question.get('options')
        require(
            isinstance(options, list) and MIN_OPTIONS <= len(options) <= MAX_OPTIONS,
            f'{where} needs 2 to {MAX_OPTIONS} options',
        )
        cleaned=[]
        ids=set()
        for option in options:
            require(
                isinstance(option, dict) and not set(option) - {'id', 'label', 'description'},
                where + ' options take id, label and an optional description',
            )
            oid=_ident(option.get('id'),where+' option id')
            require(oid not in ids,where+' option ids must be unique')
            ids.add(oid)
            item={'id':oid,'label':_text(option.get('label'),where+' option label',MAX_LABEL)}
            description=_text(option.get('description'),where+' option description',MAX_DESCRIPTION,required=False)
            if description:
                item['description']=description
            cleaned.append(item)
        recommended=question.get('recommended')
        require(recommended is None or recommended in ids,where+' recommended must be one of its option ids')
        clean.append(
            {
                'id': qid,
                'prompt': _text(question.get('prompt'), where + ' prompt', MAX_PROMPT),
                'type': kind,
                'options': cleaned,
                **({'recommended': recommended} if recommended else {}),
            }
        )
    if clean and 'request_changes' not in actions:
        actions=[*actions,'request_changes']
    return {'actions':[a for a in DECISION_ACTIONS if a in actions],'questions':clean}

def allowed_actions(request: dict | None) -> list[str]:
    if not request:
        return list(DECISION_ACTIONS)
    return [*request['actions'],*(['answer'] if request['questions'] and 'approve' not in request['actions'] else [])]

def review_answers(request: dict | None, data: list | None, complete: bool) -> list[dict] | None:
    questions={q['id']:q for q in (request or {}).get('questions',[])}
    if data is None:
        data=[]
    require(isinstance(data,list),'answers must be a list')
    require(not data or questions,'This revision asks no questions; send no answers')
    answers={}
    for answer in data:
        require(
            isinstance(answer, dict) and not set(answer) - {'question_id', 'option_ids', 'note'},
            'Each answer takes question_id, option_ids and an optional note',
        )
        question=questions.get(answer.get('question_id'))
        require(question is not None,'Unknown question_id {!r}'.format(answer.get('question_id')))
        require(question['id'] not in answers,'Answer each question once')
        chosen=answer.get('option_ids')
        valid={o['id'] for o in question['options']}
        require(
            isinstance(chosen, list) and len(set(chosen)) == len(chosen) and all(o in valid for o in chosen),
            'Answer {} with option ids from that question'.format(question['id']),
        )
        require(len(chosen)<=1 or question['type']=='multiple','{} takes a single choice'.format(question['id']))
        note=answer.get('note') or ''
        require(isinstance(note,str) and len(note)<=MAX_NOTE,f'Answer notes must be at most {MAX_NOTE} characters')
        if chosen or note.strip():
            answers[question['id']] = {
                'question_id': question['id'],
                'option_ids': [o['id'] for o in question['options'] if o['id'] in chosen],
                **({'note': note.strip()} if note.strip() else {}),
            }
    if complete:
        missing=[q for q in questions if not answers.get(q,{}).get('option_ids')]
        require(not missing,'Answer every question before sending: '+', '.join(missing))
    return [answers[q] for q in questions if q in answers] or None

def _review_row(row: sqlite3.Row) -> dict:
    review=dict(row)
    for key in ('request','answers'):
        review[key]=json.loads(review[key]) if review.get(key) else None
    return review

def refuse_reserved_title(title: str, old: dict | None, reserved_ok: bool) -> None:
    reserved = is_reserved_title(title) or bool(old and is_reserved_title(old['title']))
    require(reserved_ok or not reserved, 'Role documents are written only by their role', 403)


def require_current_revision(data: dict, doc: dict) -> None:
    require_current_version(data.get('version'), doc['version'], 'document')
    require_current_version(data.get('revision'), doc['revision'], 'document', 'revision')


@dataclass(frozen=True)
class DocumentWrite:
    task: dict | None
    old: dict | None
    data: dict
    actor: str
    token: str


def is_beside_claim(task: dict | None, old: dict | None, data: dict, actor: str) -> bool:
    if not task or task['status'] != 'in_progress' or task['claim_owner'] == actor:
        return False
    if old and (old['created_by'] != actor or old['kind'] != 'document' or old['status'] != 'published'):
        return False
    return {**(old or {}), **data}.get('kind', 'document') == 'document'


def with_incident(row: dict) -> dict:
    recorded = row.pop('incident')
    return {**row, 'incident': json.loads(recorded)} if recorded else row


def without_revision_text(document: dict) -> dict:
    summaries = [{name: item[name] for name in ('revision', 'actor', 'created_at')} for item in document['revisions']]
    return {**document, 'revisions': summaries, 'revision_count': len(summaries)}


def routine_keeps_wait(task: dict, action: str) -> bool:
    if action != ROUTINE_SUBMIT:
        return False
    return task['status'] == 'needs_spec' or waits_on_kevin(task, parked_counts=True)


class Documents:
    def document(self, db: sqlite3.Connection, key: str, history: bool = False) -> dict:
        found = self.documents_by_id(db, [key.upper()], history)
        require(bool(found),f'Document not found: {key}',404)
        return found[0]

    def documents_by_id(self, db: sqlite3.Connection, ids: list[str], history: bool = False) -> list[dict]:
        wanted = json.dumps(ids)
        found = {r['id']: dict(r) for r in db.execute(
            '''SELECT d.*,t.work_type,t.status AS task_status,t.version AS task_version,t.result AS task_result
            FROM documents d
            LEFT JOIN tasks t ON t.id=d.task_id WHERE d.id IN (SELECT value FROM json_each(?))''', (wanted,))}
        for result in found.values():
            result['source'] = json.loads(result['source'])
            result.pop('source_key', None)
            result['task_has_result'] = bool((result.pop('task_result') or '').strip())
            if history:
                result.update(revisions=[], reviews=[])
        if history:
            for r in db.execute(
                'SELECT * FROM document_revisions WHERE document_id IN (SELECT value FROM json_each(?)) '
                'ORDER BY document_id,revision DESC', (wanted,)):
                found[r['document_id']]['revisions'].append({**dict(r), 'source': json.loads(r['source'])})
            for r in db.execute(
                'SELECT * FROM document_reviews WHERE document_id IN (SELECT value FROM json_each(?)) ORDER BY id',
                (wanted,)):
                found[r['document_id']]['reviews'].append(_review_row(r))
        items = [found[key] for key in ids if key in found]
        for item, decision in zip(items, self.revision_decisions(db, items), strict=True):
            item.update(decision)
        return items

    def revision_decisions(self, db: sqlite3.Connection, documents: list[dict]) -> list[dict]:
        wanted = json.dumps([doc['id'] for doc in documents])
        submits = {(r['document_id'], r['revision']): r for r in db.execute(
            "SELECT id,document_id,revision,request FROM document_reviews WHERE action='submit' AND document_id IN "
            '(SELECT value FROM json_each(?)) ORDER BY id', (wanted,))}
        answers = {r['document_id']: r for r in db.execute(
            'SELECT id,document_id,answers FROM document_reviews WHERE answers IS NOT NULL AND document_id IN '
            '(SELECT value FROM json_each(?)) ORDER BY id', (wanted,))}
        decisions = []
        for doc in documents:
            submit, answered = submits.get((doc['id'], doc['revision'])), answers.get(doc['id'])
            current = submit and answered and answered['id'] > submit['id']
            decisions.append({
                'review_request': json.loads(submit['request']) if submit and submit['request'] else None,
                'answers': json.loads(answered['answers']) if current else None,
            })
        return decisions

    def document_summaries(self, db: sqlite3.Connection, task_id: str) -> list[dict]:
        summaries = [
            dict(r)
            for r in db.execute(
                'SELECT id,task_id,project_id,kind,title,status,revision,version,updated_at FROM documents WHERE '
                'task_id=? ORDER BY updated_at DESC,id',
                (task_id,),
            )
        ]
        for summary, decision in zip(summaries, self.revision_decisions(db, summaries), strict=True):
            if decision['answers']:
                summary.update(decision)
        return summaries

    def document_detail(self, key: str) -> dict:
        with self.connect() as db:
            document = self.document(db,key,True)
            return {**document, **backlinks.document_backlinks(db, document['id'])}

    def diff_document(self, key: str, filters: dict | None = None) -> dict:
        filters=filters or {}
        def rev(name: str) -> int | None:
            value=filters.get(name)
            if value in (None,''):
                return None
            try:
                return int(value)
            except (TypeError,ValueError) as parse_error:
                raise Problem(400,name+' must be an integer revision') from parse_error
        with self.connect() as db:
            doc=self.document(db,key)
            revisions = {
                r['revision']: dict(r)
                for r in db.execute('SELECT * FROM document_revisions WHERE document_id=?', (doc['id'],))
            }
            to_rev=rev('to_revision')
            from_rev=rev('from_revision')
            if to_rev is None:
                to_rev=doc['revision']
            if from_rev is None:
                from_rev=max(to_rev-1,1)
            require(to_rev in revisions,f'Revision {to_rev} not found',404)
            require(from_rev in revisions,f'Revision {from_rev} not found',404)
            old,new=revisions[from_rev],revisions[to_rev]
            old_lines=old['content'].splitlines()
            new_lines=new['content'].splitlines()
            lines = list(
                difflib.unified_diff(
                    old_lines, new_lines, f'revision {from_rev}', f'revision {to_rev}', lineterm='', n=3
                )
            )
            added=sum(1 for line in lines if line.startswith('+') and not line.startswith('+++'))
            removed=sum(1 for line in lines if line.startswith('-') and not line.startswith('---'))
            modified=0
            for tag,i1,i2,j1,j2 in difflib.SequenceMatcher(None,old_lines,new_lines).get_opcodes():
                if tag=='replace':
                    modified+=min(i2-i1,j2-j1)
            old_source=json.loads(old['source'])
            new_source=json.loads(new['source'])
            return {
                'document_id': doc['id'],
                'from_revision': from_rev,
                'to_revision': to_rev,
                'latest_revision': doc['revision'],
                'unified_diff': '\n'.join(lines),
                'lines': lines,
                'stats': {'added': added, 'removed': removed, 'modified': modified},
                'changed': bool(lines) or old['title'] != new['title'] or old_source != new_source,
                'title': {'from': old['title'], 'to': new['title'], 'changed': old['title'] != new['title']},
                'metadata': {
                    'status': doc['status'],
                    'kind': doc['kind'],
                    'source': {'from': old_source, 'to': new_source, 'changed': old_source != new_source},
                },
                'actors': {'from': old['actor'], 'to': new['actor']},
            }

    def list_documents(self, filters: dict) -> list[dict]:
        require_optional_choice(filters.get('kind') or None, KINDS, 'document kind')
        require_optional_choice(filters.get('status') or None, DOCUMENT_STATES, 'document status')
        require_optional_choice(filters.get('work_type') or None, WORK_TYPES, 'work_type')
        sql = '''SELECT d.id,d.project_id,d.task_id,d.kind,d.title,d.status,d.revision,d.version,d.updated_at,
            d.created_by,json_extract(d.source,'$.path') AS source_path,
            CASE WHEN d.kind='incident' THEN json_extract(d.source,'$.incident') END AS incident,
            t.work_type FROM documents d LEFT JOIN tasks t ON t.id=d.task_id WHERE 1=1'''
        args=[]
        for key, column in [
            ('project_id', 'd.project_id'),
            ('task_id', 'd.task_id'),
            ('kind', 'd.kind'),
            ('status', 'd.status'),
            ('work_type', 't.work_type'),
        ]:
            if filters.get(key):
                sql+=f' AND {column}=?'
                args.append(filters[key].upper() if key == 'task_id' else filters[key])
        if filters.get('q'):
            sql+=' AND (d.title LIKE ? OR d.content LIKE ? OR d.task_id LIKE ?)'
            args.extend(['%'+filters['q']+'%']*3)
        limit, offset = page_numbers(filters, 100, 500)
        with self.connect() as db:
            self.require_project(db,filters.get('project_id'))
            require_known_reference(db, filters, 'task_id')
            rows = db.execute(sql + ' ORDER BY d.updated_at DESC,d.id LIMIT ? OFFSET ?', [*args, limit, offset])
            return [with_incident(dict(r)) for r in rows]

    def review_queue(self, filters: dict | None = None) -> list[dict]:
        return self.review_page(filters)['items']

    def review_waiting(self, filters: dict | None = None) -> list[dict]:
        return self.review_page(filters)['waiting']

    def review_page(self, filters: dict | None = None) -> dict:
        entries=self.review_entries(filters)
        waiting = [
            {
                'key': item['key'],
                'project_id': item['project_id'],
                'project_name': item['project_name'],
                'task': item['task'],
                'reason': item['task_blocked'],
            }
            for item in entries
            if item['waiting']
        ]
        return {'items': [item for item in entries if not item['waiting']], 'waiting': waiting}

    def review_count(self) -> int:
        with self.connect() as db:
            review = {
                r[0]: r[1]
                for r in db.execute("SELECT id,work_type FROM tasks WHERE status='review'" + TASK_VISIBLE_SQL)
            }
            unfinished = {r[0] for r in db.execute(
                "SELECT d.task_id FROM dependencies d JOIN tasks t ON t.id=d.depends_on JOIN tasks r ON r.id=d.task_id "
                "WHERE r.status='review' AND t.status NOT IN ('done','cancelled')")}
            subtrees = self.subtrees(db, list(review))
            in_review = [
                r[0] for r in db.execute(
                    f'SELECT task_id FROM documents WHERE id IN (SELECT id FROM ({AWAITING_DECISION_SQL}))'
                    + ACTIVE_PROJECT_SQL
                )
            ]
        with_documents = set(in_review) & set(review)
        decidable = sum(
            key in with_documents or not (key in unfinished or gating(work_type, subtrees[key]))
            for key, work_type in review.items()
        )
        return decidable + sum(task_id not in review for task_id in in_review)

    def review_entries(self, filters: dict | None = None) -> list[dict]:
        filters=filters or {}
        project=filters.get('project_id')
        hidden_tasks,hidden_documents=visible_task_sql(filters),visible_document_sql(filters)
        with self.connect() as db:
            self.require_project(db,project)
            projects={row['id']:row['name'] for row in db.execute('SELECT id,name FROM projects')}
            task_ids = [
                row['id']
                for row in db.execute(
                    "SELECT id FROM tasks WHERE status='review' AND (? IS NULL OR project_id=?)"
                    + hidden_tasks
                    + ' ORDER BY updated_at DESC,id',
                    (project, project),
                )
            ]
            items=[]
            by_task={}
            drafts = db.execute(
                "SELECT id,project_id,task_id,kind,title,revision,version,created_by,"
                f"(id IN ({ASIDE_DRAFTS_SQL}) OR id IN (SELECT id FROM ({SUPERSEDED_SUBMISSIONS_SQL}))) AS aside "
                "FROM documents WHERE status='draft' AND task_id IS NOT NULL"
            ).fetchall()
            subtrees = self.subtrees(db, task_ids)
            for task in self.tasks_by_id(db, task_ids):
                task_id = task['id']
                blocked = self.approval_block_reason(task, gating(task.get('work_type'), subtrees[task_id]))
                item = {
                    'key': task_id,
                    'kind': 'task',
                    'project_id': task['project_id'],
                    'project_name': projects.get(task['project_id'], task['project_id']),
                    'task': task,
                    'documents': [],
                    'drafts': [dict(row) for row in drafts if row['task_id'] == task_id and not row['aside']],
                    'other_drafts': [dict(row) for row in drafts if row['task_id'] == task_id and row['aside']],
                    'task_blocked': blocked,
                    'waiting': bool(blocked),
                }
                items.append(item)
                by_task[task_id]=item
            docs = db.execute(
                f"""SELECT d.id,project_id,task_id,CASE WHEN d.revision>shown.revision THEN coalesce((
                SELECT json_extract(w.body,'$.kind') FROM events w
                WHERE w.kind IN ('document_created','document_revised') AND w.task_id IS d.task_id
                AND CASE WHEN json_valid(w.body) THEN json_extract(w.body,'$.document_id')=d.id
                AND json_extract(w.body,'$.revision')=shown.revision END
                ),kind) ELSE kind END AS kind,shown.title,'in_review' AS status,shown.revision,version,
                updated_at,created_by,(SELECT status FROM tasks WHERE tasks.id=d.task_id) AS task_status,
                CASE WHEN d.revision>shown.revision THEN d.revision END AS newer_draft
                FROM ({AWAITING_DECISION_SQL}) awaiting JOIN documents d ON d.id=awaiting.id
                JOIN document_revisions shown ON shown.document_id=d.id AND shown.revision=awaiting.revision
                WHERE (? IS NULL OR project_id=?)"""
                + hidden_documents
                + ' ORDER BY updated_at DESC,d.id',
                (project, project),
            ).fetchall()
            documents = [dict(row) for row in docs]
            for document, decision in zip(documents, self.revision_decisions(db, documents), strict=True):
                document['review_request'] = decision['review_request']
                if document['task_id'] in by_task:
                    by_task[document['task_id']]['documents'].append(document)
                    by_task[document['task_id']]['kind']='task+documents'
                    by_task[document['task_id']]['waiting']=False
                else:
                    items.append({'key':document['id'],'kind':'document','project_id':document['project_id'],'project_name':projects.get(document['project_id'],document['project_id']),'task':None,'documents':[document],'task_blocked':'','waiting':False})
            for item in items:
                timestamps=[doc['updated_at'] for doc in item['documents']]
                if item['task']:
                    timestamps.append(item['task']['updated_at'])
                item['updated_at']=max(timestamps,default=0)
            items.sort(key=lambda item:(item['updated_at'],item['key']))
            return items

    def refresh_digest(self, project_id: str) -> None:
        update_digest(self, project_id, time.time())

    def editable_document(self, db: sqlite3.Connection, key: str, actor: str) -> dict:
        doc=self.document(db,key)
        require_own_document_for_bullpen(actor,doc['created_by'])
        return doc

    def _guard_document_write(self, db: sqlite3.Connection, write: DocumentWrite) -> bool:
        task = write.task
        if not task:
            return False
        if not write.token and is_beside_claim(task, write.old, write.data, write.actor):
            return True
        required = task['status'] == 'in_progress' or bool(write.token)
        self.guard_claim(db, task['id'], write.actor, write.token, required=required)
        return False

    def save_document(
            self, data: dict, actor: str, key: str | None = None, token: str = '', reserved_ok: bool = False,
    ) -> dict:
        with self.connect() as db:
            old_kind = self.document(db, key)['kind'] if key else None
        require(incidents.KIND not in (data.get('kind'), old_kind), 'Incidents are written with save_incident')
        source = data.get('source')
        require(not isinstance(source, dict) or incidents.KIND not in source,
                'source.incident is reserved for save_incident')
        return self.write_document(data, actor, key, token, reserved_ok)

    def write_document(self, data: dict, actor: str, key: str | None, token: str, reserved_ok: bool) -> dict:
        with self.transaction() as db:
            old=self.editable_document(db,key,actor) if key else None
            reserved=is_reserved_title(data.get('title')) or bool(old and is_reserved_title(old['title']))
            require(reserved_ok or not reserved, 'Role documents are written only by their role', 403)
            source_key=string(data,'source_key',limit=500) or None
            prior = self.imported_duplicate(db, data, source_key) if not old else None
            if prior:
                return prior
            task_id=old['task_id'] if old else string(data,'task_id') or None
            task=self.task(db,task_id) if task_id else None
            project = (
                old['project_id']
                if old
                else (task['project_id'] if task else string(data, 'project_id', required=True))
            )
            self.project(db,project)
            require(not data.get('project_id') or data['project_id']==project,'Document scope cannot change')
            beside_claim = self._guard_document_write(db, DocumentWrite(task, old, data, actor, token))
            if old:
                require_current_version(data.get('version'), old['version'], 'document')
                require(
                    old['status'] != 'in_review' or self.may_revise_document(db, task, old, actor),
                    'Document is in review; only its submitter or a human may revise it',
                    409,
                )
            values={**(old or {}),**data}
            title=string(values,'title',required=True,limit=300)
            refuse_reserved_title(title, old, reserved_ok)
            string(values,'content',required=True,limit=1000000)
            content=values['content']
            kind=values.get('kind','document')
            require_choice(kind, KINDS, 'document kind')
            source=values.get('source',{})
            require(
                isinstance(source, dict) and len(json.dumps(source)) <= MAX_SOURCE_JSON_CHARS,
                'source must be a small metadata object',
            )
            now=time.time()
            key=old['id'] if old else 'DOC-'+secrets.token_hex(6).upper()
            revision=old['revision']+1 if old else 1
            status = 'published' if beside_claim else (
                'draft'
                if task
                or kind in ('proposal', 'research')
                or (
                    old
                    and old['status'] in ('approved', 'answered', 'in_review', 'changes_requested', 'rejected', 'draft')
                )
                or (old and old['status'] == 'published' and kind not in ('memory', incidents.KIND))
                else 'published'
            )
            status = self.draft_if_kevin_was_sent_it(db, key, status, actor)
            if old:
                require(
                    any(values.get(k) != old[k] for k in ('title', 'content', 'kind', 'source')),
                    'No document content changes',
                )
                db.execute(
                    'UPDATE documents SET title=?,content=?,kind=?,source=?,revision=?,version=version+1,status=?,'
                    'updated_at=? WHERE id=?',
                    (title, content, kind, json.dumps(source), revision, status, now, key),
                )
            else:
                db.execute(
                    '''INSERT INTO \
documents(id,project_id,task_id,title,content,kind,status,revision,version,source,source_key,created_by,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,1,1,?,?,?,?,?)''',
                    (
                        key,
                        project,
                        task['id'] if task else None,
                        title,
                        content,
                        kind,
                        status,
                        json.dumps(source),
                        source_key,
                        actor,
                        now,
                        now,
                    ),
                )
            db.execute(
                'INSERT INTO document_revisions(document_id,revision,title,content,actor,created_at,source) VALUES(?,'
                '?,?,?,?,?,?)',
                (key, revision, title, content, actor, now, json.dumps(source)),
            )
            index_search_item(
                db, 'documents', key, project, task['id'] if task else '', key, kind,
                old['created_by'] if old else actor, now, title, content,
            )
            self.event(
                db,
                task['id'] if task else None,
                project,
                'document_revised' if old else 'document_created',
                actor,
                json.dumps({
                    'document_id': key, 'title': title, 'kind': kind, 'revision': revision,
                    **({'revised_from': old['status']} if old else {}),
                }),
            )
            if task:
                self.touch_task_for_document(db, task, key, actor, now)
            return {**self.document(db,key,True), **template_hint(kind, content)}

    def imported_duplicate(self, db: sqlite3.Connection, data: dict, source_key: str | None) -> dict | None:
        if not source_key:
            return None
        prior=db.execute('SELECT id FROM documents WHERE source_key=?',(source_key,)).fetchone()
        if not prior:
            return None
        prior=self.document(db,prior[0],True)
        require(
            prior['project_id'] == data.get('project_id')
            and prior['title'] == data.get('title')
            and prior['content'] == data.get('content'),
            'Source already imported; revise the existing document with its current version',
            409,
        )
        return prior

    def touch_task_for_document(self, db: sqlite3.Connection, task: dict, key: str, actor: str, now: float) -> None:
        reopens = task['status']=='review' and self.may_reopen_review(db,task,actor)
        if reopens and not self.revises_shown_proposal(db,task,key,actor):
            cleared = {'review_reason': None, 'review_question': None}
            self.change_status(db, task['id'], StatusChange('ready', actor, now, cleared))
            self.event(db,task['id'],task['project_id'],'updated',actor,json.dumps({'status':'ready'}))
        else:
            db.execute(
                'UPDATE tasks SET updated_at=?,updated_by=? WHERE id=?', (now, actor, task['id'])
            )

    def revises_shown_proposal(self, db: sqlite3.Connection, task: dict, key: str, actor: str) -> bool:
        if actor == HUMAN_ACTOR or task.get('review_reason') != PROPOSAL_REVIEW:
            return False
        return db.execute(
            f'SELECT 1 FROM ({SUPERSEDED_SUBMISSIONS_SQL}) WHERE id=? '
            f'UNION ALL SELECT 1 FROM ({LATE_DRAFTS_SQL}) WHERE id=?', (key, key)
        ).fetchone() is not None

    def may_revise_document(self, db: sqlite3.Connection, task: dict | None, doc: dict, actor: str) -> bool:
        if task and task['status'] == 'review':
            return self.may_revise_in_review(db, task, actor)
        if actor == HUMAN_ACTOR or (task and task['claim_active'] and task['claim_owner'] == actor):
            return True
        submitted = db.execute(
            "SELECT actor FROM document_reviews WHERE document_id=? AND action='submit' ORDER BY id DESC LIMIT 1",
            (doc['id'],),
        ).fetchone()
        return actor == (submitted['actor'] if submitted else doc['created_by'])

    def may_reopen_review(self, db: sqlite3.Connection, task: dict, actor: str) -> bool:
        if actor != HUMAN_ACTOR and task.get('review_reason') == 'decision':
            return False
        return self.may_revise_in_review(db, task, actor)

    def may_revise_in_review(self, db: sqlite3.Connection, task: dict, actor: str) -> bool:
        if actor == HUMAN_ACTOR:
            return True
        if human_hold_labels(task) or task.get('review_reason') == SECURITY_CLOSE:
            return False
        return actor == self.review_submitter(db, task['id'])

    def move_task_with_document(self, db: sqlite3.Connection, task: dict, doc: dict, action: str, actor: str) -> None:
        if task['status']=='done' and action!='request_changes':
            return
        if is_held(db, task['id']) or routine_keeps_wait(task, action):
            return
        if task['status']=='done':
            self._require_reopen_allowed(db, task)
        working=task['status']=='in_progress' or task['claim_active']
        if action not in SUBMIT_ACTIONS and (task['status']=='cancelled' or working):
            return
        if action in SUBMIT_ACTIONS and (
            task['status'] == 'review' or (actor != HUMAN_ACTOR and waits_on_kevins_list(task))
        ):
            return
        status=task_status_after(action,task['status'])
        now=time.time()
        unclaimed = {'claim_owner': None, 'claim_token': None, 'claim_until': None}
        self.change_status(db, task['id'], StatusChange(status, actor, now, unclaimed))
        reason=SECURITY_CLOSE if is_security_ticket(task) else PROPOSAL_REVIEW
        if status!=task['status']:
            change={'status':status,'review_reason':reason} if status=='review' else {'status':status}
            if task['blocker'] and status != 'blocked':
                change['blocker'] = None
            self.event(db,task['id'],task['project_id'],'updated',actor,json.dumps(change))
        if action in SUBMIT_ACTIONS:
            if action=='submit' or is_security_ticket(task):
                db.execute('UPDATE tasks SET review_reason=?,review_question=NULL WHERE id=?',(reason,task['id']))
            claimed=task['status']=='in_progress'
            self.close_investigation_on_submit(db,task['id'],doc,actor,claimed)
        else:
            db.execute('UPDATE tasks SET review_reason=NULL,review_question=NULL WHERE id=? AND status!=?',
                       (task['id'], 'review'))

    def close_investigation_on_submit(
            self, db: sqlite3.Connection, task_id: str, doc: dict, actor: str, claimed: bool
    ) -> None:
        task=self.task(db,task_id)
        unanswered = self.unanswered_decision_review_at(db, task_id)
        if actor==HUMAN_ACTOR or not claimed or unanswered or proposal_close_problems(db,task):
            return
        result=task['result'].strip() or (
            f"Document {doc['id']} (revision {doc['revision']}) submitted for review; its review is the human gate."
        )
        columns = {'result': result, 'review_reason': None}
        self.change_status(db, task_id, StatusChange('done', actor, time.time(), columns))
        self.event(db,task_id,task['project_id'],'auto_done',actor,json.dumps({'note':AUTO_DONE_NOTE,'via':PROPOSAL_REVIEW,'actor':actor}))

    @staticmethod
    def is_routine_submission(task: dict | None, doc: dict, action: str, actor: str, data: dict) -> bool:
        if action != 'submit' or data.get('routine') is not True:
            return False
        if doc['kind'] not in ROUTINE_DOCUMENT_KINDS or doc['created_by'] != actor:
            return False
        if task is None:
            return True
        return not (is_security_ticket(task) or human_hold_labels(task))

    @staticmethod
    def check_review_request(data: dict, human: bool) -> tuple[str, str]:
        action=string(data,'action',required=True)
        require_choice(
            action,
            ('submit', 'publish', 'approve', 'answer', 'request_changes', 'reject'),
            'document review action',
        )
        require(
            action == 'submit' or data.get('routine') is None,
            'Only a submission can be routine',
        )
        require(
            data.get('routine') is None or type(data.get('routine')) is bool,
            'routine must be true or false',
        )
        require(
            data.get('routine') is not True or data.get('decision') is None,
            'A routine document asks Kevin nothing, so it cannot carry a decision. Remove decision, or leave '
            'routine unset to send it for review',
        )
        feedback=string(data,'feedback',required=action in ('request_changes','reject'))
        require(action in ('submit','publish') or human,'Review decisions require a signed-in human in the web UI',403)
        require(action=='submit' or data.get('decision') is None,'Only a submission can attach a decision')
        require(
            action not in ('submit', 'publish') or data.get('answers') is None,
            'Only a human decision can carry answers',
        )
        return action,feedback

    def review_document(self, key: str, data: dict, actor: str, token: str = '', human: bool = False) -> dict:
        try:
            return self.decide_document(key, data, actor, token, human)
        except ReopenRefused as refused:
            self.keep_refused_feedback(refused, key, data, actor)
            raise

    def keep_refused_feedback(self, refused: ReopenRefused, key: str, data: dict, actor: str) -> None:
        body = (
            f"Change request on document {key.upper()} (revision {data['revision']}) was refused: {refused.message}\n\n"
            f"Feedback:\n{string(data, 'feedback')[:KEPT_FEEDBACK_CHARS]}"
        )
        self.comment(refused.task_id, {'body': body}, actor, system=True)

    def revision_to_decide(self, db: sqlite3.Connection, doc: dict, data: dict, action: str) -> dict:
        superseded = db.execute(
            f'SELECT revision FROM ({SUPERSEDED_SUBMISSIONS_SQL}) WHERE id=?', (doc['id'],)
        ).fetchone()
        decides = action not in ('submit', 'publish') and type(data.get('revision')) is int
        if superseded and decides and data['revision'] == superseded['revision']:
            shown = {**doc, 'status': 'in_review', 'revision': superseded['revision']}
            doc = {**shown, **self.revision_decisions(db, [shown])[0]}
        require_current_revision(data, doc)
        return doc

    def draft_if_kevin_was_sent_it(self, db: sqlite3.Connection, key: str, status: str, actor: str) -> str:
        if actor != HUMAN_ACTOR and self.publishes_what_kevin_was_sent(db, key, status):
            return 'draft'
        return status

    @staticmethod
    def publishes_what_kevin_was_sent(db: sqlite3.Connection, key: str, status: str) -> bool:
        return status == 'published' and db.execute(SENT_TO_KEVIN_SQL, (key,)).fetchone() is not None

    def refuse_agent_publishing_what_kevin_was_sent(
            self, db: sqlite3.Connection, key: str, status: str, human: bool
    ) -> None:
        require(
            human or not self.publishes_what_kevin_was_sent(db, key, status),
            'Kevin was already asked to review this document, so no revision of it can be published '
            'without them. Call submit_document without routine to send this revision to Kevin',
            409,
        )

    def decide_document(self, key: str, data: dict, actor: str, token: str, human: bool) -> dict:
        action,feedback=self.check_review_request(data,human)
        request=review_request(data.get('decision')) if action=='submit' else None
        with self.transaction() as db:
            doc=self.document(db,key)
            require_own_document_for_bullpen(actor,doc['created_by'])
            task=self.task(db,doc['task_id']) if doc['task_id'] else None
            if task:
                self.refuse_while_question_open(db, task['id'])
            doc=self.revision_to_decide(db,doc,data,action)
            answers=None
            routine=self.is_routine_submission(task,doc,action,actor,data)
            if action in ('submit','publish'):
                if task:
                    require(task['status'] not in TERMINAL,'Reopen the task before submitting a document',409)
                    self.guard_claim(db,task['id'],actor,token,required=task['status']=='in_progress' or bool(token))
                require(
                    doc['status'] in ('draft', 'changes_requested', 'published'),
                    'Only drafts or requested revisions can be submitted',
                    409,
                )
                if task:
                    require(not task['blocked_by'],'Resolve task dependencies before submitting review',409)
                if action=='publish':
                    require(
                        not task and doc['kind'] not in ('proposal', 'research'),
                        'Publish is for general project knowledge. This document belongs to a task: call '
                        'submit_document so Kevin can approve it from the review screen',
                    )
                status='published' if action=='publish' or routine else 'in_review'
            else:
                require(doc['status']=='in_review','Only a submitted document can receive a review decision',409)
                asked=doc['review_request']
                require(
                    action in allowed_actions(asked),
                    f'This revision does not offer {action}; '
                    f'choose one of: {", ".join(allowed_actions(asked))}',
                    409,
                )
                answers=review_answers(asked,data.get('answers'),complete=action in ('approve','answer'))
                status={'approve':'approved','answer':'answered','request_changes':'changes_requested','reject':'rejected'}[action]
            self.refuse_agent_publishing_what_kevin_was_sent(db, doc['id'], status, human)
            now=time.time()
            db.execute(
                'UPDATE documents SET status=CASE WHEN revision>? THEN status ELSE ? END,version=version+1,'
                'updated_at=? WHERE id=?',
                (doc['revision'], status, now, doc['id']),
            )
            db.execute(
                'INSERT INTO document_reviews(document_id,revision,action,feedback,actor,created_at,request,answers) '
                'VALUES(?,?,?,?,?,?,?,?)',
                (
                    doc['id'],
                    doc['revision'],
                    action,
                    feedback,
                    actor,
                    now,
                    json.dumps(request) if request else None,
                    json.dumps(answers) if answers else None,
                ),
            )
            if task:
                self.move_task_with_document(db,task,doc,ROUTINE_SUBMIT if routine else action,actor)
            payload={'document_id':doc['id'],'revision':doc['revision'],'feedback':feedback}
            if answers:
                payload['answers']=answers
            self.event(db,doc['task_id'],doc['project_id'],'document_'+action,actor,json.dumps(payload))
            reviewed=self.document(db,doc['id'],True)
        if status=='published' and action=='submit':
            self.refresh_digest(doc['project_id'])
        return reviewed
