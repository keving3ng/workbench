"""SQLite domain layer. Every write, audit event and claim is one transaction."""
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from .documents import Documents
from .artifacts import Artifacts
from .planning import Planning

STATES = ('backlog', 'ready', 'in_progress', 'blocked', 'review', 'done', 'cancelled')
TERMINAL = ('done', 'cancelled')
WORK_TYPES = ('planned', 'experimental', 'research', 'proposal')

class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message

def require(ok, message, status=400):
    if not ok:
        raise Problem(status, message)

def string(data, key, default='', required=False, limit=50000):
    value = data.get(key, default)
    require(isinstance(value, str) and len(value) <= limit, f'{key} must be text (maximum {limit} characters)')
    require(not required or bool(value.strip()), f'{key} is required')
    return value.strip()

class Connection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()

class Store(Documents, Artifacts, Planning):
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            if self.frozen():
                self.schema_version=db.execute('PRAGMA user_version').fetchone()[0]
                require(self.schema_version in (3,4),'Frozen database needs a controlled migration',503)
                return
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
                    repo_url TEXT NOT NULL, locations TEXT NOT NULL, instructions TEXT NOT NULL,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    number INTEGER NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
                    acceptance TEXT NOT NULL, status TEXT NOT NULL, priority INTEGER NOT NULL,
                    labels TEXT NOT NULL, result TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    claim_owner TEXT, claim_token TEXT, claim_until REAL,
                    idempotency_key TEXT UNIQUE, UNIQUE(project_id,number));
                CREATE TABLE IF NOT EXISTS dependencies (
                    task_id TEXT REFERENCES tasks(id), depends_on TEXT REFERENCES tasks(id),
                    PRIMARY KEY(task_id, depends_on));
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT REFERENCES tasks(id),
                    project_id TEXT REFERENCES projects(id), kind TEXT NOT NULL,
                    actor TEXT NOT NULL, body TEXT NOT NULL, reply_to INTEGER REFERENCES events(id),
                    created_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS task_queue ON tasks(project_id,status,priority,created_at);
                CREATE INDEX IF NOT EXISTS event_ticket ON events(task_id,id);
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
                    title TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
                    revision INTEGER NOT NULL, version INTEGER NOT NULL,
                    created_by TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS document_revisions (
                    document_id TEXT NOT NULL REFERENCES documents(id), revision INTEGER NOT NULL,
                    title TEXT NOT NULL, content TEXT NOT NULL, actor TEXT NOT NULL, created_at REAL NOT NULL,
                    PRIMARY KEY(document_id,revision));
                CREATE TABLE IF NOT EXISTS document_reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,
                    revision INTEGER NOT NULL, action TEXT NOT NULL, feedback TEXT NOT NULL,
                    actor TEXT NOT NULL, created_at REAL NOT NULL,
                    FOREIGN KEY(document_id,revision) REFERENCES document_revisions(document_id,revision));
                CREATE INDEX IF NOT EXISTS documents_by_task ON documents(task_id,updated_at);
                CREATE INDEX IF NOT EXISTS document_review_queue ON documents(status,updated_at);
            ''')
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('BEGIN IMMEDIATE')
            if 'work_type' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute("ALTER TABLE tasks ADD COLUMN work_type TEXT NOT NULL DEFAULT 'planned'")
            if 'project_id' not in {r[1] for r in db.execute('PRAGMA table_info(documents)')}:
                db.execute('''CREATE TABLE documents_v3 (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    task_id TEXT REFERENCES tasks(id), title TEXT NOT NULL, content TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'document', status TEXT NOT NULL,
                    revision INTEGER NOT NULL, version INTEGER NOT NULL,
                    source TEXT NOT NULL DEFAULT '{}', source_key TEXT UNIQUE,
                    created_by TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)''')
                db.execute('''INSERT INTO documents_v3(id,project_id,task_id,title,content,status,revision,version,created_by,created_at,updated_at)
                    SELECT d.id,t.project_id,d.task_id,d.title,d.content,d.status,d.revision,d.version,d.created_by,d.created_at,d.updated_at
                    FROM documents d JOIN tasks t ON t.id=d.task_id''')
                db.execute('DROP TABLE documents')
                db.execute('ALTER TABLE documents_v3 RENAME TO documents')
            if 'source' not in {r[1] for r in db.execute('PRAGMA table_info(document_revisions)')}:
                db.execute("ALTER TABLE document_revisions ADD COLUMN source TEXT NOT NULL DEFAULT '{}'")
            db.execute('CREATE INDEX IF NOT EXISTS documents_by_task ON documents(task_id,updated_at)')
            db.execute('CREATE INDEX IF NOT EXISTS document_review_queue ON documents(status,updated_at)')
            db.execute('CREATE INDEX IF NOT EXISTS project_knowledge ON documents(project_id,kind,updated_at)')
            db.execute('''CREATE TABLE IF NOT EXISTS artifacts (
                id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),
                task_id TEXT REFERENCES tasks(id),document_id TEXT REFERENCES documents(id),
                filename TEXT NOT NULL,mime_type TEXT NOT NULL,sha256 TEXT NOT NULL,
                size INTEGER NOT NULL,content BLOB NOT NULL,source TEXT NOT NULL,
                source_key TEXT UNIQUE,created_by TEXT NOT NULL,created_at REAL NOT NULL)''')
            if 'source' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute("ALTER TABLE tasks ADD COLUMN source TEXT NOT NULL DEFAULT '{}'")
            db.execute('''CREATE TABLE IF NOT EXISTS milestones (
                id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),number INTEGER NOT NULL,
                title TEXT NOT NULL,description TEXT NOT NULL,outcome TEXT NOT NULL,status TEXT NOT NULL,
                target_date TEXT,version INTEGER NOT NULL,created_by TEXT NOT NULL,
                created_at REAL NOT NULL,updated_at REAL NOT NULL,idempotency_key TEXT UNIQUE,
                UNIQUE(project_id,number))''')
            columns={r[1] for r in db.execute('PRAGMA table_info(tasks)')}
            if 'parent_id' not in columns:db.execute('ALTER TABLE tasks ADD COLUMN parent_id TEXT REFERENCES tasks(id)')
            if 'milestone_id' not in columns:db.execute('ALTER TABLE tasks ADD COLUMN milestone_id TEXT REFERENCES milestones(id)')
            db.execute('CREATE INDEX IF NOT EXISTS task_parent ON tasks(parent_id,status)')
            db.execute('CREATE INDEX IF NOT EXISTS task_milestone ON tasks(milestone_id,status)')
            db.execute('PRAGMA user_version=4')
            self.schema_version=4
            require(not db.execute('PRAGMA foreign_key_check').fetchall(),'Database migration has invalid references',500)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, factory=Connection)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA busy_timeout=15000')
        return db

    def frozen(self):
        state=self.path.with_name('agent-backend.json')
        return state.exists() and json.loads(state.read_text()).get('mode') in ('frozen','retired')

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            require(not self.frozen(),'Local writes are frozen for NAS onboarding. Use the authoritative deployed service after cutover.',503)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def event(self, db, task, project, kind, actor, body, reply=None):
        return db.execute('INSERT INTO events(task_id,project_id,kind,actor,body,reply_to,created_at) VALUES(?,?,?,?,?,?,?)',
                          (task, project, kind, actor, body, reply, time.time())).lastrowid

    def project(self, db, key):
        row = db.execute('SELECT * FROM projects WHERE id=?', (key,)).fetchone()
        require(row is not None, 'Project not found', 404)
        item = dict(row)
        item['locations'] = json.loads(item['locations'])
        return item

    def task(self, db, key):
        row = db.execute('SELECT * FROM tasks WHERE id=?', (key.upper(),)).fetchone()
        require(row is not None, 'Task not found', 404)
        item = dict(row)
        item.pop('idempotency_key')
        item.pop('claim_token')
        item['labels'] = json.loads(item['labels'])
        item['source'] = json.loads(item['source'])
        item['depends_on'] = [r[0] for r in db.execute('SELECT depends_on FROM dependencies WHERE task_id=? ORDER BY depends_on', (item['id'],))]
        item['blocked_by'] = [r[0] for r in db.execute("SELECT t.id FROM dependencies d JOIN tasks t ON t.id=d.depends_on WHERE d.task_id=? AND t.status!='done'", (item['id'],))]
        item['claim_active'] = bool(item['claim_until'] and item['claim_until'] > time.time())
        return self.hierarchy(db,item)

    def projects(self):
        with self.connect() as db:
            return [self.project(db, r[0]) for r in db.execute('SELECT id FROM projects ORDER BY name')]

    def save_project(self, data, actor, key=None):
        key = key or string(data, 'id', required=True, limit=16).lower()
        require(bool(re.fullmatch('[a-z][a-z0-9_]{1,15}', key)), 'Project id: 2–16 lowercase letters, digits or underscores; start with a letter')
        with self.transaction() as db:
            previous = self.project(db, key) if db.execute('SELECT 1 FROM projects WHERE id=?', (key,)).fetchone() else None
            require(previous is not None or 'name' in data, 'name is required')
            values = {**(previous or {}), **data}
            locations = values.get('locations', {})
            require(isinstance(locations, dict) and all(isinstance(k, str) and isinstance(v, str) and len(k) < 100 and len(v) < 2000 for k,v in locations.items()), 'locations must map machine names to repository paths')
            now = time.time()
            db.execute('''INSERT INTO projects VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                       name=excluded.name,description=excluded.description,repo_url=excluded.repo_url,
                       locations=excluded.locations,instructions=excluded.instructions,updated_at=excluded.updated_at''',
                       (key, string(values, 'name', required=True, limit=200), string(values, 'description'),
                        string(values, 'repo_url', limit=2000), json.dumps(locations), string(values, 'instructions'),
                        previous['created_at'] if previous else now, now))
            self.event(db, None, key, 'project_updated' if previous else 'project_created', actor, key)
            return self.project(db, key)

    def listing(self, filters):
        with self.connect() as db:
            sql, args = 'SELECT id FROM tasks WHERE 1=1', []
            for key in ('project_id', 'status', 'claim_owner', 'work_type', *(['parent_id'] if self.schema_version>=4 else [])):
                if filters.get(key):
                    sql += f' AND {key}=?'
                    args.append(filters[key])
            if self.schema_version>=4 and str(filters.get('roots_only','')).lower() in ('1','true'):
                sql+=' AND parent_id IS NULL'
            if filters.get('milestone_id'):
                if self.schema_version<4:return []
                sql+=''' AND id IN (WITH RECURSIVE scope(id,milestone_id) AS (
                    SELECT id,milestone_id FROM tasks WHERE parent_id IS NULL UNION ALL
                    SELECT c.id,coalesce(c.milestone_id,s.milestone_id) FROM tasks c JOIN scope s ON c.parent_id=s.id)
                    SELECT id FROM scope WHERE milestone_id=?)'''
                args.append(filters['milestone_id'].upper())
            if filters.get('q'):
                sql += ' AND (title LIKE ? OR description LIKE ? OR id LIKE ?)'
                args.extend(['%' + filters['q'] + '%'] * 3)
            if filters.get('label'):
                sql += ' AND EXISTS (SELECT 1 FROM json_each(tasks.labels) WHERE value=?)'
                args.append(filters['label'])
            try:
                limit = max(1, min(500, int(filters.get('limit', 100))))
                offset = max(0, int(filters.get('offset', 0)))
            except (ValueError, TypeError):
                raise Problem(400, 'limit and offset must be integers')
            rows = db.execute(sql + ' ORDER BY priority,created_at,id LIMIT ? OFFSET ?', args + [limit, offset]).fetchall()
            return [self.task(db, r[0]) for r in rows]

    def validate_task(self, data):
        require(data['status'] in STATES, 'Invalid status')
        require(data['work_type'] in WORK_TYPES, 'work_type must be planned, experimental, research or proposal')
        require(type(data['priority']) is int and 0 <= data['priority'] <= 4, 'priority must be 0 (urgent) through 4 (low)')
        require(isinstance(data['labels'], list) and len(data['labels']) <= 30 and all(isinstance(v,str) and 0 < len(v) <= 100 for v in data['labels']), 'labels must be a list of up to 30 short strings')
        for key in ('title', 'description', 'acceptance', 'result'):
            string(data, key, required=key=='title', limit=300 if key=='title' else 50000)
        require(data['status'] != 'done' or bool(data['result'].strip()), 'Completing a task requires result (summary and evidence)')

    def dependencies(self, db, key, project, values, validate_graph=True):
        require(isinstance(values,list) and len(values) <= 100 and all(isinstance(v,str) for v in values), 'depends_on must be a list of task IDs')
        values = list(dict.fromkeys(v.upper() for v in values))
        for dep in values:
            require(dep != key, 'Task cannot depend on itself')
            self.task(db, dep)
            cycle = db.execute('''WITH RECURSIVE ancestors(id) AS (
                SELECT depends_on FROM dependencies WHERE task_id=? UNION
                SELECT d.depends_on FROM dependencies d JOIN ancestors a ON d.task_id=a.id)
                SELECT 1 FROM ancestors WHERE id=?''', (dep,key)).fetchone()
            require(not cycle, 'Dependency would create a cycle', 409)
        db.execute('DELETE FROM dependencies WHERE task_id=?', (key,))
        db.executemany('INSERT INTO dependencies VALUES(?,?)', [(key,v) for v in values])
        if validate_graph:self.validate_work_graph(db)

    def create_task(self, data, actor, token=''):
        project = string(data, 'project_id', required=True)
        idem = string(data, 'idempotency_key', limit=200) or None
        with self.transaction() as db:
            if idem:
                old = db.execute('SELECT id FROM tasks WHERE idempotency_key=?', (idem,)).fetchone()
                if old:
                    require(self.task(db, old[0])['project_id'] == project, 'Idempotency key already used in a different project', 409)
                    return self.task(db, old[0])
            self.project(db, project)
            values = {**dict(title='',description='',acceptance='',status='backlog',priority=3,labels=[],result='',work_type='planned'), **data}
            self.validate_task(values)
            source=data.get('source',{})
            require(isinstance(source,dict) and len(json.dumps(source))<=10000,'source must be a small metadata object')
            number = db.execute('SELECT coalesce(max(number),0)+1 FROM tasks WHERE project_id=?', (project,)).fetchone()[0]
            key = f'{project.upper()}-{number}'
            scope={'parent_id':data.get('parent_id'),'milestone_id':data.get('milestone_id')}
            self.task_scope(db,key,project,scope,actor,token)
            now = time.time()
            db.execute('''INSERT INTO tasks(id,project_id,number,title,description,acceptance,status,priority,labels,result,created_by,created_at,updated_at,idempotency_key,work_type,source,parent_id,milestone_id)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                       (key,project,number,values['title'].strip(),values['description'],values['acceptance'],values['status'],values['priority'],json.dumps(values['labels']),values['result'],actor,now,now,idem,values['work_type'],json.dumps(source),scope['parent_id'],scope['milestone_id']))
            self.dependencies(db,key,project,data.get('depends_on',[]))
            require(values['status'] not in ('in_progress','review'), 'New tasks must be backlog, ready, blocked, done or cancelled')
            self.event(db,key,project,'created',actor,json.dumps({**{k:values[k] for k in ('title','description','acceptance','status','priority','labels','result','work_type')},'depends_on':data.get('depends_on',[]),**scope}))
            return self.task(db,key)

    def guard_claim(self, db, key, actor, token, required=False):
        row = db.execute('SELECT claim_owner,claim_token,claim_until FROM tasks WHERE id=?',(key,)).fetchone()
        active = row['claim_until'] and row['claim_until'] > time.time()
        if required or active:
            require(active and row['claim_owner'] == actor and secrets.compare_digest((row['claim_token'] or '').encode(), (token or '').encode()), 'Active claim and its token required; another worker may own this task', 409)

    def update_task(self,key,data,actor,token):
        with self.transaction() as db:
            old = self.task(db,key)
            key = old['id']
            require(type(data.get('version')) is int and data['version'] == old['version'], 'Send the current version to prevent overwriting another edit', 409)
            allowed = ('title','description','acceptance','status','priority','labels','result','work_type','parent_id','milestone_id')
            values = {**old, **{k:v for k,v in data.items() if k in allowed}}
            self.validate_task(values)
            self.guard_claim(db,key,actor,token,required=bool(token) or (old['status']=='in_progress' and values['status'] in ('in_progress','review','done')))
            require(values['status'] != 'in_progress' or old['claim_active'], 'Claim this task before starting it', 409)
            if any(k in data and data[k]!=old[k] for k in ('parent_id','milestone_id')):
                self.task_scope(db,key,old['project_id'],values,actor,token)
            if values['status'] in TERMINAL:
                require(not any(child['status'] not in TERMINAL for child in self.descendants(db,key)),
                        'Finish or cancel all subtickets before closing the parent',409)
            if values['status'] not in TERMINAL:
                ancestor=values.get('parent_id')
                while ancestor:
                    parent=self.task(db,ancestor)
                    require(parent['status'] not in TERMINAL,'Reopen the parent hierarchy before reopening a subticket',409)
                    ancestor=parent['parent_id']
                milestone=values.get('milestone_id') or (self.task(db,values['parent_id'])['effective_milestone_id'] if values.get('parent_id') else None)
                if milestone:require(self.milestone(db,milestone)['status'] not in TERMINAL,'Reopen the milestone before reopening its work',409)
            if 'depends_on' in data:
                self.dependencies(db,key,old['project_id'],data['depends_on'],validate_graph=False)
            if values['status'] in ('in_progress','review','done'):
                require(not self.task(db,key)['blocked_by'], 'Unfinished dependencies block this transition', 409)
            if values['status']=='done':
                require(not db.execute("SELECT 1 FROM documents WHERE task_id=? AND status IN ('draft','in_review','changes_requested')",(key,)).fetchone(),
                        'Finish document reviews before completing this task',409)
            db.execute('''UPDATE tasks SET title=?,description=?,acceptance=?,status=?,priority=?,labels=?,result=?,work_type=?,parent_id=?,milestone_id=?,version=version+1,updated_at=? WHERE id=?''',
                (values['title'].strip(),values['description'],values['acceptance'],values['status'],values['priority'],json.dumps(values['labels']),values['result'],values['work_type'],values['parent_id'],values['milestone_id'],time.time(),key))
            if any(k in data for k in ('parent_id','depends_on')):
                self.validate_work_graph(db)
            if values['status'] != 'in_progress':
                db.execute('UPDATE tasks SET claim_owner=NULL,claim_token=NULL,claim_until=NULL WHERE id=?',(key,))
            changes = {k:values[k] for k in allowed if values[k] != old[k]}
            if 'depends_on' in data:
                changes['depends_on'] = data['depends_on']
            self.event(db,key,old['project_id'],'updated',actor,json.dumps(changes))
            return self.task(db,key)

    def claim(self,data,actor,key=None,token=None,action='claim'):
        work_type = data.get('work_type')
        require(work_type is None or work_type in WORK_TYPES,'Invalid work_type')
        ttl = data.get('lease_seconds',1800)
        require(type(ttl) is int and 60 <= ttl <= 86400, 'lease_seconds must be 60–86400')
        with self.transaction() as db:
            now = time.time()
            if not key:
                require(action=='claim', 'Task ID required')
                project = string(data,'project_id',required=True)
                self.project(db,project)
                row = db.execute('''SELECT t.id FROM tasks t WHERE project_id=? AND (? IS NULL OR work_type=?) AND (status='ready' OR (status='in_progress' AND claim_until<=?))
                    AND (claim_until IS NULL OR claim_until<=?)
                    AND NOT EXISTS (SELECT 1 FROM tasks child WHERE child.parent_id=t.id AND child.status NOT IN ('done','cancelled'))
                    AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on WHERE d.task_id=t.id AND dep.status!='done')
                    ORDER BY priority,created_at,id LIMIT 1''',(project,work_type,work_type,now,now)).fetchone()
                require(row is not None,'No ready tasks available',404)
                key = row[0]
            task = self.task(db,key)
            key = task['id']
            if action in ('heartbeat','release'):
                self.guard_claim(db,key,actor,token,True)
            else:
                require(not any(child['status'] not in TERMINAL for child in self.descendants(db,key)),'Work on unfinished subtickets before claiming their parent',409)
                require(task['status'] in ('ready','in_progress') and not task['claim_active'] and not task['blocked_by'], 'Task is claimed, not ready, or has unfinished dependencies',409)
            if action=='release':
                db.execute("UPDATE tasks SET status='ready',claim_owner=NULL,claim_token=NULL,claim_until=NULL,version=version+1,updated_at=? WHERE id=?",(now,key))
            else:
                token = token if action=='heartbeat' else secrets.token_urlsafe(32)
                db.execute("UPDATE tasks SET status='in_progress',claim_owner=?,claim_token=?,claim_until=?,version=version+1,updated_at=? WHERE id=?",(actor,token,now+ttl,now,key))
            if action != 'heartbeat':
                self.event(db,key,task['project_id'],action,actor,string(data,'reason') or action)
            result = self.task(db,key)
            if action != 'release':
                result['claim_token'] = token
            result['documents'] = self.document_summaries(db,key)
            result['project'] = self.project(db,task['project_id'])
            return result

    def detail(self,key):
        with self.connect() as db:
            task = self.task(db,key)
            task['parent'] = self.task(db,task['parent_id']) if task['parent_id'] else None
            task['children'] = [self.task(db,child) for child in task['child_ids']]
            task['milestone'] = self.milestone(db,task['effective_milestone_id']) if task['effective_milestone_id'] else None
            task['documents'] = self.document_summaries(db,task['id'])
            task['project'] = self.project(db,task['project_id'])
            task['events'] = [dict(r) for r in db.execute('SELECT * FROM events WHERE task_id=? ORDER BY id',(task['id'],))]
            return task

    def comment(self,key,data,actor):
        body = string(data,'body',required=True)
        reply = data.get('reply_to')
        with self.transaction() as db:
            task = self.task(db,key)
            if reply is not None:
                require(type(reply) is int and db.execute("SELECT 1 FROM events WHERE id=? AND task_id=? AND kind='comment'",(reply,task['id'])).fetchone(), 'reply_to must reference a comment on this task')
            event = self.event(db,task['id'],task['project_id'],'comment',actor,body,reply)
            return dict(db.execute('SELECT * FROM events WHERE id=?',(event,)).fetchone())

    def events(self,after,project=None):
        try:
            after = int(after)
        except (TypeError,ValueError):
            raise Problem(400,'after must be an event ID')
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT * FROM events WHERE id>? AND (? IS NULL OR project_id=?) ORDER BY id LIMIT 500',(after,project,project))]

    def export(self):
        import base64
        with self.connect() as db:
            db.execute('BEGIN')
            artifacts=[]
            for row in db.execute('SELECT id FROM artifacts'):
                value=self.artifact(db,row[0],True)
                value['content_base64']=base64.b64encode(value.pop('content')).decode()
                artifacts.append(value)
            return {'schema_version':self.schema_version,'exported_at':time.time(),
                'projects':[self.project(db,r[0]) for r in db.execute('SELECT id FROM projects')],
                'tasks':[self.task(db,r[0]) for r in db.execute('SELECT id FROM tasks')],
                'documents':[self.document(db,r[0],True) for r in db.execute('SELECT id FROM documents')],
                'milestones':[self.milestone(db,r[0]) for r in db.execute('SELECT id FROM milestones')] if self.schema_version>=4 else [],
                'artifacts':artifacts,'events':[dict(r) for r in db.execute('SELECT * FROM events ORDER BY id')]}

    def backup(self,destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as src, sqlite3.connect(destination) as dst:
            src.backup(dst)
            require(dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok','Backup integrity check failed',500)
        destination.chmod(0o600)
        return str(destination)
