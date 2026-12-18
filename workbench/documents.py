"""Project knowledge, immutable document revisions, and explicit review decisions."""
import difflib
import json
import re
import secrets
import sqlite3
import time

from workbench.errors import Problem, require, string
from workbench.paused import ACTIVE_PROJECT_SQL, TASK_VISIBLE_SQL, visible_document_sql, visible_task_sql
from workbench.planning import gating
from workbench.review_reasons import (
    HUMAN_ACTOR,
    PROPOSAL_REVIEW,
    SECURITY_CLOSE,
    held_labels,
    is_security_ticket,
    proposal_close_problems,
)
from workbench.role_memory import is_reserved_title
from workbench.statuses import TERMINAL
from workbench.verified_done import AUTO_DONE_NOTE

MAX_SOURCE_JSON_CHARS = 10000
MIN_OPTIONS = 2

KINDS=('document','memory','proposal','research','decision')
DECISION_ACTIONS=('approve','reject','request_changes')
# BENCH-94 limits on the decision a submission may ask for.
MAX_QUESTIONS,MAX_OPTIONS,MAX_PROMPT,MAX_LABEL,MAX_DESCRIPTION,MAX_NOTE=10,12,300,80,200,2000
ANSWER_ID=re.compile(r'^[a-z0-9][a-z0-9_-]{0,39}$')

def _text(value: object, name: str, limit: int, required: bool = True) -> str:
    if value is None and not required:
        return ''
    require(isinstance(value,str) and value.strip()!='',name+' is required')
    value=value.strip()
    require(len(value)<=limit,'%s must be at most %d characters'%(name,limit))
    require('\n' not in value and '\r' not in value,name+' must be one line')
    return value

def _ident(value: object, name: str) -> str:
    require(
        isinstance(value, str) and ANSWER_ID.match(value) is not None,
        name + ' must be 1-40 lowercase letters, digits, "_" or "-"',
    )
    return value

def review_request(data: object) -> dict | None:
    """Validate the decision a document submission asks for (BENCH-94). None means the default buttons."""
    if data is None:
        return None
    require(isinstance(data,dict),'decision must be an object')
    require(not set(data)-{'actions','questions'},'decision accepts only actions and questions')
    questions=data.get('questions',[])
    require(isinstance(questions,list),'decision.questions must be a list')
    require(len(questions)<=MAX_QUESTIONS,'decision allows at most %d questions'%MAX_QUESTIONS)
    actions=data.get('actions',[] if questions else list(DECISION_ACTIONS))
    require(
        isinstance(actions, list) and all(a in DECISION_ACTIONS for a in actions),
        'decision.actions must list approve, reject or request_changes',
    )
    require(len(set(actions))==len(actions),'decision.actions must not repeat')
    require(actions or questions,'decision needs at least one action or question so the reviewer can answer')
    clean=[]
    seen=set()
    for index,question in enumerate(questions,1):
        where='question %d'%index
        require(isinstance(question,dict),where+' must be an object')
        require(
            not set(question) - {'id', 'prompt', 'type', 'options', 'recommended'},
            where + ' accepts only id, prompt, type, options and recommended',
        )
        qid=_ident(question.get('id'),where+' id')
        require(qid not in seen,'Question ids must be unique')
        seen.add(qid)
        kind=question.get('type','single')
        require(kind in ('single','multiple'),where+' type must be single or multiple')
        options=question.get('options')
        require(
            isinstance(options, list) and MIN_OPTIONS <= len(options) <= MAX_OPTIONS,
            '%s needs 2 to %d options' % (where, MAX_OPTIONS),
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
    # Request changes is always offered with questions, so the reviewer is never forced into a listed option.
    if clean and 'request_changes' not in actions:
        actions=[*actions,'request_changes']
    return {'actions':[a for a in DECISION_ACTIONS if a in actions],'questions':clean}

def allowed_actions(request: dict | None) -> list[str]:
    """Human decisions a submitted revision offers; 'answer' records answers when approval is not offered."""
    if not request:
        return list(DECISION_ACTIONS)
    return [*request['actions'],*(['answer'] if request['questions'] and 'approve' not in request['actions'] else [])]

def review_answers(request: dict | None, data: list | None, complete: bool) -> list[dict] | None:
    """Validate a reviewer's answers against the submitted questions; complete requires every question."""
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
        require(isinstance(note,str) and len(note)<=MAX_NOTE,'Answer notes must be at most %d characters'%MAX_NOTE)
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
    # BENCH-178: role documents are written only by the role module, never by a generic write.
    reserved = is_reserved_title(title) or bool(old and is_reserved_title(old['title']))
    require(reserved_ok or not reserved, 'Role documents are written only by their role', 403)


class Documents:
    def document(self, db: sqlite3.Connection, key: str, history: bool = False) -> dict:
        row=db.execute('''SELECT d.*,t.work_type,t.status AS task_status FROM documents d
            LEFT JOIN tasks t ON t.id=d.task_id WHERE d.id=?''',(key.upper(),)).fetchone()
        require(row is not None,'Document not found',404)
        result=dict(row)
        result['source']=json.loads(result['source'])
        result.pop('source_key',None)
        if history:
            result['revisions'] = [
                {**dict(r), 'source': json.loads(r['source'])}
                for r in db.execute(
                    'SELECT * FROM document_revisions WHERE document_id=? ORDER BY revision DESC', (result['id'],)
                )
            ]
            result['reviews'] = [
                _review_row(r)
                for r in db.execute('SELECT * FROM document_reviews WHERE document_id=? ORDER BY id', (result['id'],))
            ]
        result.update(self.revision_decision(db,result['id'],result['revision']))
        return result

    def revision_decision(self, db: sqlite3.Connection, doc_id: str, revision: int) -> dict:
        """The decision asked of a revision's latest submission and the answers recorded for it (BENCH-94)."""
        submit = db.execute(
            "SELECT id,request FROM document_reviews WHERE document_id=? AND revision=? AND action='submit' ORDER BY "
            "id DESC LIMIT 1",
            (doc_id, revision),
        ).fetchone()
        if not submit:
            return {'review_request':None,'answers':None}
        answered = db.execute(
            "SELECT answers FROM document_reviews WHERE document_id=? AND id>? AND answers IS NOT NULL ORDER BY id "
            "DESC LIMIT 1",
            (doc_id, submit['id']),
        ).fetchone()
        return {
            'review_request': json.loads(submit['request']) if submit['request'] else None,
            'answers': json.loads(answered['answers']) if answered else None,
        }

    def document_summaries(self, db: sqlite3.Connection, task_id: str) -> list[dict]:
        summaries = [
            dict(r)
            for r in db.execute(
                'SELECT id,task_id,project_id,kind,title,status,revision,version,updated_at FROM documents WHERE '
                'task_id=? ORDER BY updated_at DESC,id',
                (task_id,),
            )
        ]
        for summary in summaries:
            decision=self.revision_decision(db,summary['id'],summary['revision'])
            if decision['answers']:
                summary.update(decision) # answered questions show on the task
        return summaries

    def document_detail(self, key: str) -> dict:
        with self.connect() as db:
            return self.document(db,key,True)

    def diff_document(self, key: str, filters: dict | None = None) -> dict:
        """Unified diff between two immutable revisions (defaults: previous -> latest)."""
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
                    old_lines, new_lines, 'revision %d' % from_rev, 'revision %d' % to_rev, lineterm='', n=3
                )
            )
            added=sum(1 for line in lines if line.startswith('+') and not line.startswith('+++'))
            removed=sum(1 for line in lines if line.startswith('-') and not line.startswith('---'))
            # A modified line is counted as one removal paired with one addition.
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
        sql = '''SELECT d.id,d.project_id,d.task_id,d.kind,d.title,d.status,d.revision,d.version,d.updated_at,
            d.created_by,json_extract(d.source,'$.path') AS source_path,t.work_type FROM documents d LEFT JOIN tasks \
t ON t.id=d.task_id WHERE 1=1'''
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
                args.append(filters[key])
        if filters.get('q'):
            sql+=' AND (d.title LIKE ? OR d.content LIKE ? OR d.task_id LIKE ?)'
            args.extend(['%'+filters['q']+'%']*3)
        try:
            limit=max(1,min(500,int(filters.get('limit',100))))
            offset=max(0,int(filters.get('offset',0)))
        except (ValueError,TypeError) as parse_error:
            raise Problem(400,'limit and offset must be integers') from parse_error
        with self.connect() as db:
            self.require_project(db,filters.get('project_id'))
            return [
                dict(r)
                for r in db.execute(sql + ' ORDER BY d.updated_at DESC,d.id LIMIT ? OFFSET ?', [*args, limit, offset])
            ]

    def review_queue(self, filters: dict | None = None) -> list[dict]:
        """Return every pending human review, grouping submitted documents with their task.

        BENCH-125: a task whose approval the server would refuse (open subtickets, unfinished
        dependencies) is not offered for a decision. Without documents it leaves the queue (see
        review_waiting); with documents it stays for the documents and carries task_blocked."""
        return self.review_page(filters)['items']

    def review_waiting(self, filters: dict | None = None) -> list[dict]:
        """Tasks in review that cannot be decided yet, each with the reason."""
        return self.review_page(filters)['waiting']

    def review_page(self, filters: dict | None = None) -> dict:
        """The review queue and the waiting list from one pass (BENCH-142: /api/reviews built them twice)."""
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
        """Pending grouped items in the unified review queue. BENCH-142: counts without building full tasks or
        reading review requests. BENCH-185: paused and archived projects are not counted."""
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
                r[0] for r in db.execute("SELECT task_id FROM documents WHERE status='in_review'" + ACTIVE_PROJECT_SQL)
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
        # BENCH-185: tickets held by paused and archived projects wait out of the queue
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
                "SELECT id,project_id,task_id,kind,title,revision,version FROM documents WHERE status='draft' AND "
                "task_id IS NOT NULL"
            ).fetchall()
            for task_id in task_ids:
                task=self.task(db,task_id)
                blocked=self.approval_block_reason(db,task)
                item = {
                    'key': task_id,
                    'kind': 'task',
                    'project_id': task['project_id'],
                    'project_name': projects.get(task['project_id'], task['project_id']),
                    'task': task,
                    'documents': [],
                    'drafts': [dict(row) for row in drafts if row['task_id'] == task_id],
                    'task_blocked': blocked,
                    'waiting': bool(blocked),
                }
                items.append(item)
                by_task[task_id]=item
            docs = db.execute(
                """SELECT id,project_id,task_id,kind,title,status,revision,version,updated_at,created_by,
                (SELECT status FROM tasks WHERE tasks.id=documents.task_id) AS task_status
                FROM documents WHERE status='in_review' AND (? IS NULL OR project_id=?)"""
                + hidden_documents
                + ' ORDER BY updated_at DESC,id',
                (project, project),
            ).fetchall()
            for row in docs:
                document=dict(row)
                document['review_request']=self.revision_decision(db,document['id'],document['revision'])['review_request']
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
            # BENCH-145: oldest first, so the longest wait is decided first.
            items.sort(key=lambda item:(item['updated_at'],item['key']))
            return items

    def save_document(
            self, data: dict, actor: str, key: str | None = None, token: str = '', reserved_ok: bool = False,
    ) -> dict:
        with self.transaction() as db:
            old=self.document(db,key) if key else None
            # BENCH-178: role documents are written only by the role module, never by a generic write.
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
            if task:
                # BENCH-184: a closed task still takes new revisions; only its claim, while held, fences the write.
                self.guard_claim(db,task['id'],actor,token,required=task['status']=='in_progress' or bool(token))
            if old:
                require(
                    type(data.get('version')) is int and data['version'] == old['version'],
                    'Document changed; reread it and send its current version',
                    409,
                )
            values={**(old or {}),**data}
            title=string(values,'title',required=True,limit=300)
            refuse_reserved_title(title, old, reserved_ok)
            string(values,'content',required=True,limit=1000000)
            content=values['content'] # preserve imported text exactly, including trailing newlines
            kind=values.get('kind','document')
            require(kind in KINDS,'Invalid document kind')
            source=values.get('source',{})
            require(
                isinstance(source, dict) and len(json.dumps(source)) <= MAX_SOURCE_JSON_CHARS,
                'source must be a small metadata object',
            )
            now=time.time()
            key=old['id'] if old else 'DOC-'+secrets.token_hex(6).upper()
            revision=old['revision']+1 if old else 1
            status = (
                'draft'
                if task
                or kind in ('proposal', 'research')
                or (
                    old
                    and old['status'] in ('approved', 'answered', 'in_review', 'changes_requested', 'rejected', 'draft')
                )
                else 'published'
            )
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
            if task:
                self.touch_task_for_document(db, task, project, actor, now)
            self.index_search_item(
                db, 'documents', key, project, task['id'] if task else '', key, kind, actor, now, title, content
            )
            self.event(
                db,
                task['id'] if task else None,
                project,
                'document_revised' if old else 'document_created',
                actor,
                json.dumps({'document_id': key, 'title': title, 'kind': kind, 'revision': revision}),
            )
            return self.document(db,key,True)

    def imported_duplicate(self, db: sqlite3.Connection, data: dict, source_key: str | None) -> dict | None:
        """The already imported document for this source key, when the new write is an identical re-import."""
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

    def touch_task_for_document(self, db: sqlite3.Connection, task: dict, project: str, actor: str, now: float) -> None:
        # BENCH-145: only the review's submitter (or a human) pulls a task out of review by writing a
        # document; another agent's document waits beside it, so it cannot take over the review.
        if task['status']=='review' and self.may_reopen_review(db,task,actor):
            db.execute(
                "UPDATE tasks SET status='ready',review_reason=NULL,review_question=NULL,version=version+1,"
                "updated_at=?,updated_by=? WHERE id=?",
                (now, actor, task['id']),
            )
            self.event(db,task['id'],project,'updated',actor,json.dumps({'status':'ready'}))
        else:
            db.execute(
                'UPDATE tasks SET updated_at=?,updated_by=? WHERE id=?', (now, actor, task['id'])
            )  # content-only writes do not invalidate the task version

    def may_reopen_review(self, db: sqlite3.Connection, task: dict, actor: str) -> bool:
        """A document write pulls a task out of review only for a human, or for the review's own submitter when no
        held label (security, human-step, decision, ...) keeps the ticket with Kevin: the same gate as every other
        review exit."""
        if actor == HUMAN_ACTOR:
            return True
        if held_labels(task) or task.get('review_reason') == SECURITY_CLOSE:
            return False
        return actor == self.review_submitter(db, task['id'])

    def move_task_with_document(self, db: sqlite3.Connection, task: dict, doc: dict, action: str, actor: str) -> None:
        """A submission puts the task in review; requested changes send it back to ready. Other decisions leave a
        task's status alone; a decision on the document of a done task, or a submission on a task already in review,
        leaves the task untouched. BENCH-184: a decision leaves a cancelled task, and a task an agent is working on,
        exactly as they are: its claim and lease stay with the agent, and only a task-state change reopens it."""
        if task['status']=='done' and action!='request_changes':
            return
        working=task['status']=='in_progress' or task['claim_active']
        if action!='submit' and (task['status']=='cancelled' or working):
            return
        if task['status']=='review' and action=='submit':
            return  # BENCH-145: a further document leaves the review, its reason and its submitter as they are
        status='review' if action=='submit' else ('ready' if action=='request_changes' else task['status'])
        now=time.time()
        db.execute(
            'UPDATE tasks SET status=?,version=version+1,updated_at=?,updated_by=?,claim_owner=NULL,'
            'claim_token=NULL,claim_until=NULL,completed_at=NULL WHERE id=?',
            (status, now, actor, task['id']),
        )
        if status!=task['status']:
            # BENCH-145: the audit trail names who put the task in review, so review_submitter reads this cycle.
            self.event(db,task['id'],task['project_id'],'updated',actor,json.dumps({'status':status}))
        if action=='submit':
            # The caller fenced an in_progress task on its claim, so only the claim holder's submit can complete it.
            claimed=task['status']=='in_progress'
            self.close_investigation_on_submit(db,task['id'],doc,actor,claimed)
        else:
            db.execute('UPDATE tasks SET review_reason=NULL,review_question=NULL WHERE id=? AND status!=?',
                       (task['id'], 'review'))

    def close_investigation_on_submit(
            self, db: sqlite3.Connection, task_id: str, doc: dict, actor: str, claimed: bool
    ) -> None:
        """BENCH-145: a submitted document puts its task in review for proposal_review. An investigation an agent
        submits while holding its claim, with nothing else open, completes instead, recorded as auto-done; the
        document stays in the review queue. A human's submission waits for the human's own decision, as task
        submissions do."""
        task=self.task(db,task_id)
        reason=SECURITY_CLOSE if is_security_ticket(task) else PROPOSAL_REVIEW
        db.execute('UPDATE tasks SET review_reason=?,review_question=NULL WHERE id=?',(reason,task_id))
        if actor==HUMAN_ACTOR or not claimed or proposal_close_problems(db,task):
            return
        result=task['result'].strip() or (
            f"Document {doc['id']} (revision {doc['revision']}) submitted for review; its review is the human gate."
        )
        db.execute(
            "UPDATE tasks SET status='done',result=?,review_reason=NULL,completed_at=? WHERE id=?",
            (result, time.time(), task_id),
        )
        self.event(db,task_id,task['project_id'],'auto_done',actor,json.dumps({'note':AUTO_DONE_NOTE,'via':PROPOSAL_REVIEW,'actor':actor}))
        self.release_dependants(db,task_id,actor)

    @staticmethod
    def check_review_request(data: dict, human: bool) -> tuple[str, str]:
        """Validate the action and who may take it; returns (action, feedback)."""
        action=string(data,'action',required=True)
        require(
            action in ('submit', 'publish', 'approve', 'answer', 'request_changes', 'reject'),
            'Invalid document review action',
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
        action,feedback=self.check_review_request(data,human)
        request=review_request(data.get('decision')) if action=='submit' else None
        with self.transaction() as db:
            doc=self.document(db,key)
            task=self.task(db,doc['task_id']) if doc['task_id'] else None
            require(
                type(data.get('version')) is int
                and data['version'] == doc['version']
                and type(data.get('revision')) is int
                and data['revision'] == doc['revision'],
                'Document changed; review its current revision before deciding',
                409,
            )
            answers=None
            if action in ('submit','publish'):
                if task:
                    # BENCH-184: only a submission moves the task, so only a submission needs it open. Decisions
                    # below are taken whatever the task's status or claim.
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
                status='published' if action=='publish' else 'in_review'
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
            now=time.time()
            db.execute('UPDATE documents SET status=?,version=version+1,updated_at=? WHERE id=?',(status,now,doc['id']))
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
                self.move_task_with_document(db,task,doc,action,actor)
            payload={'document_id':doc['id'],'revision':doc['revision'],'feedback':feedback}
            if answers:
                payload['answers']=answers
            self.event(db,doc['task_id'],doc['project_id'],'document_'+action,actor,json.dumps(payload))
            return self.document(db,doc['id'],True)
