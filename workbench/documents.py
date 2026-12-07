"""Project knowledge, immutable document revisions, and explicit review decisions."""
import difflib
import json
import secrets
import time

KINDS=('document','memory','proposal','research','decision')

class Documents:
    def document(self,db,key,history=False):
        from .store import require
        row=db.execute('''SELECT d.*,t.work_type,t.status AS task_status FROM documents d
            LEFT JOIN tasks t ON t.id=d.task_id WHERE d.id=?''',(key.upper(),)).fetchone()
        require(row is not None,'Document not found',404)
        result=dict(row);result['source']=json.loads(result['source']);result.pop('source_key',None)
        if history:
            result['revisions']=[{**dict(r),'source':json.loads(r['source'])} for r in db.execute('SELECT * FROM document_revisions WHERE document_id=? ORDER BY revision DESC',(result['id'],))]
            result['reviews']=[dict(r) for r in db.execute('SELECT * FROM document_reviews WHERE document_id=? ORDER BY id',(result['id'],))]
        return result

    def document_summaries(self,db,task_id):
        return [dict(r) for r in db.execute('SELECT id,task_id,project_id,kind,title,status,revision,version,updated_at FROM documents WHERE task_id=? ORDER BY updated_at DESC,id',(task_id,))]

    def document_detail(self,key):
        with self.connect() as db:return self.document(db,key,True)

    def diff_document(self,key,filters=None):
        """Unified diff between two immutable revisions (defaults: previous -> latest)."""
        from .store import Problem,require
        filters=filters or {}
        def rev(name):
            value=filters.get(name)
            if value in (None,''):return None
            try:return int(value)
            except (TypeError,ValueError):raise Problem(400,name+' must be an integer revision')
        with self.connect() as db:
            doc=self.document(db,key)
            revisions={r['revision']:dict(r) for r in db.execute('SELECT * FROM document_revisions WHERE document_id=?',(doc['id'],))}
            to_rev=rev('to_revision');from_rev=rev('from_revision')
            if to_rev is None:to_rev=doc['revision']
            if from_rev is None:from_rev=max(to_rev-1,1)
            require(to_rev in revisions,'Revision %s not found'%to_rev,404)
            require(from_rev in revisions,'Revision %s not found'%from_rev,404)
            old,new=revisions[from_rev],revisions[to_rev]
            old_lines=old['content'].splitlines();new_lines=new['content'].splitlines()
            lines=list(difflib.unified_diff(old_lines,new_lines,'revision %d'%from_rev,'revision %d'%to_rev,lineterm='',n=3))
            added=sum(1 for l in lines if l.startswith('+') and not l.startswith('+++'))
            removed=sum(1 for l in lines if l.startswith('-') and not l.startswith('---'))
            # A modified line is counted as one removal paired with one addition.
            modified=0
            for tag,i1,i2,j1,j2 in difflib.SequenceMatcher(None,old_lines,new_lines).get_opcodes():
                if tag=='replace':modified+=min(i2-i1,j2-j1)
            old_source=json.loads(old['source']);new_source=json.loads(new['source'])
            return {'document_id':doc['id'],'from_revision':from_rev,'to_revision':to_rev,'latest_revision':doc['revision'],
                'unified_diff':'\n'.join(lines),'lines':lines,'stats':{'added':added,'removed':removed,'modified':modified},
                'changed':bool(lines) or old['title']!=new['title'] or old_source!=new_source,
                'title':{'from':old['title'],'to':new['title'],'changed':old['title']!=new['title']},
                'metadata':{'status':doc['status'],'kind':doc['kind'],'source':{'from':old_source,'to':new_source,'changed':old_source!=new_source}},
                'actors':{'from':old['actor'],'to':new['actor']}}

    def list_documents(self,filters):
        from .store import Problem
        sql='''SELECT d.id,d.project_id,d.task_id,d.kind,d.title,d.status,d.revision,d.version,d.updated_at,
            d.created_by,json_extract(d.source,'$.path') AS source_path,t.work_type FROM documents d LEFT JOIN tasks t ON t.id=d.task_id WHERE 1=1'''
        args=[]
        for key,column in [('project_id','d.project_id'),('task_id','d.task_id'),('kind','d.kind'),('status','d.status'),('work_type','t.work_type')]:
            if filters.get(key):sql+=f' AND {column}=?';args.append(filters[key])
        if filters.get('q'):
            sql+=' AND (d.title LIKE ? OR d.content LIKE ? OR d.task_id LIKE ?)';args.extend(['%'+filters['q']+'%']*3)
        try:limit=max(1,min(500,int(filters.get('limit',100))));offset=max(0,int(filters.get('offset',0)))
        except (ValueError,TypeError):raise Problem(400,'limit and offset must be integers')
        with self.connect() as db:
            self.require_project(db,filters.get('project_id'))
            return [dict(r) for r in db.execute(sql+' ORDER BY d.updated_at DESC,d.id LIMIT ? OFFSET ?',args+[limit,offset])]

    def review_queue(self,filters=None):
        """Return every pending human review, grouping submitted documents with their task."""
        filters=filters or {};project=filters.get('project_id')
        with self.connect() as db:
            self.require_project(db,project)
            projects={row['id']:row['name'] for row in db.execute('SELECT id,name FROM projects')}
            task_ids=[row['id'] for row in db.execute("SELECT id FROM tasks WHERE status='review' AND (? IS NULL OR project_id=?) ORDER BY updated_at DESC,id",(project,project))]
            items=[];by_task={}
            for task_id in task_ids:
                task=self.task(db,task_id)
                item={'key':task_id,'kind':'task','project_id':task['project_id'],'project_name':projects.get(task['project_id'],task['project_id']),'task':task,'documents':[]}
                items.append(item);by_task[task_id]=item
            docs=db.execute("""SELECT id,project_id,task_id,kind,title,status,revision,version,updated_at,created_by
                FROM documents WHERE status='in_review' AND (? IS NULL OR project_id=?) ORDER BY updated_at DESC,id""",(project,project)).fetchall()
            for row in docs:
                document=dict(row)
                if document['task_id'] in by_task:
                    by_task[document['task_id']]['documents'].append(document)
                    by_task[document['task_id']]['kind']='task+documents'
                else:
                    items.append({'key':document['id'],'kind':'document','project_id':document['project_id'],'project_name':projects.get(document['project_id'],document['project_id']),'task':None,'documents':[document]})
            for item in items:
                timestamps=[doc['updated_at'] for doc in item['documents']]
                if item['task']:timestamps.append(item['task']['updated_at'])
                item['updated_at']=max(timestamps,default=0)
            items.sort(key=lambda item:(-item['updated_at'],item['key']))
            return items

    def save_document(self,data,actor,key=None,token=''):
        from .store import require,string,TERMINAL
        with self.transaction() as db:
            old=self.document(db,key) if key else None
            source_key=string(data,'source_key',limit=500) or None
            if not old and source_key:
                prior=db.execute('SELECT id FROM documents WHERE source_key=?',(source_key,)).fetchone()
                if prior:
                    prior=self.document(db,prior[0],True)
                    require(prior['project_id']==data.get('project_id') and prior['title']==data.get('title') and prior['content']==data.get('content'),'Source already imported; revise the existing document with its current version',409)
                    return prior
            task_id=old['task_id'] if old else string(data,'task_id') or None
            task=self.task(db,task_id) if task_id else None
            project=old['project_id'] if old else (task['project_id'] if task else string(data,'project_id',required=True))
            self.project(db,project)
            require(not data.get('project_id') or data['project_id']==project,'Document scope cannot change')
            if task:
                require(task['status'] not in TERMINAL,'Reopen the task before writing a document',409)
                self.guard_claim(db,task['id'],actor,token,required=task['status']=='in_progress' or bool(token))
            if old:require(type(data.get('version')) is int and data['version']==old['version'],'Document changed; reread it and send its current version',409)
            values={**(old or {}),**data}
            title=string(values,'title',required=True,limit=300)
            string(values,'content',required=True,limit=1000000)
            content=values['content'] # preserve imported text exactly, including trailing newlines
            kind=values.get('kind','document');require(kind in KINDS,'Invalid document kind')
            source=values.get('source',{});require(isinstance(source,dict) and len(json.dumps(source))<=10000,'source must be a small metadata object')
            now=time.time();key=old['id'] if old else 'DOC-'+secrets.token_hex(6).upper();revision=old['revision']+1 if old else 1
            status='draft' if task or kind in ('proposal','research') or (old and old['status'] in ('approved','in_review','changes_requested','rejected','draft')) else 'published'
            if old:
                require(any(values.get(k)!=old[k] for k in ('title','content','kind','source')),'No document content changes')
                db.execute('UPDATE documents SET title=?,content=?,kind=?,source=?,revision=?,version=version+1,status=?,updated_at=? WHERE id=?',(title,content,kind,json.dumps(source),revision,status,now,key))
            else:
                db.execute('''INSERT INTO documents(id,project_id,task_id,title,content,kind,status,revision,version,source,source_key,created_by,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,1,1,?,?,?,?,?)''',(key,project,task['id'] if task else None,title,content,kind,status,json.dumps(source),source_key,actor,now,now))
            db.execute('INSERT INTO document_revisions(document_id,revision,title,content,actor,created_at,source) VALUES(?,?,?,?,?,?,?)',(key,revision,title,content,actor,now,json.dumps(source)))
            if task:
                if task['status']=='review':db.execute("UPDATE tasks SET status='ready',version=version+1,updated_at=? WHERE id=?",(now,task['id']))
                else:db.execute('UPDATE tasks SET updated_at=? WHERE id=?',(now,task['id']))  # content-only writes do not invalidate the task version
            self.index_search_item(db, 'documents', key, project, task['id'] if task else '', key, kind, actor, now, title, content)
            self.event(db,task['id'] if task else None,project,'document_revised' if old else 'document_created',actor,json.dumps({'document_id':key,'title':title,'kind':kind,'revision':revision}))
            return self.document(db,key,True)

    def review_document(self,key,data,actor,token='',human=False):
        from .store import require,string,TERMINAL
        action=string(data,'action',required=True);require(action in ('submit','publish','approve','request_changes','reject'),'Invalid document review action')
        feedback=string(data,'feedback',required=action in ('request_changes','reject'))
        require(action in ('submit','publish') or human,'Review decisions require a signed-in human in the web UI',403)
        with self.transaction() as db:
            doc=self.document(db,key);task=self.task(db,doc['task_id']) if doc['task_id'] else None
            require(type(data.get('version')) is int and data['version']==doc['version'] and type(data.get('revision')) is int and data['revision']==doc['revision'],'Document changed; review its current revision before deciding',409)
            if task:require(task['status'] not in TERMINAL,'Reopen the task before reviewing a document',409)
            if action in ('submit','publish'):
                if task:self.guard_claim(db,task['id'],actor,token,required=task['status']=='in_progress' or bool(token))
                require(doc['status'] in ('draft','changes_requested','published'),'Only drafts or requested revisions can be submitted',409)
                if task:require(not task['blocked_by'],'Resolve task dependencies before submitting review',409)
                if action=='publish':require(not task and doc['kind'] not in ('proposal','research'),'Publish is for general project knowledge; submit task deliverables for review')
                status='published' if action=='publish' else 'in_review'
            else:
                require(doc['status']=='in_review','Only a submitted document can receive a review decision',409)
                if task:require(not task['claim_active'] and task['status']!='in_progress','Requeue expired work or ask the working agent to finish and submit its documents before reviewing',409)
                status={'approve':'approved','request_changes':'changes_requested','reject':'rejected'}[action]
            now=time.time()
            db.execute('UPDATE documents SET status=?,version=version+1,updated_at=? WHERE id=?',(status,now,doc['id']))
            db.execute('INSERT INTO document_reviews(document_id,revision,action,feedback,actor,created_at) VALUES(?,?,?,?,?,?)',(doc['id'],doc['revision'],action,feedback,actor,now))
            if task:
                task_status='review' if action=='submit' else ('ready' if action=='request_changes' else task['status'])
                db.execute('UPDATE tasks SET status=?,version=version+1,updated_at=?,claim_owner=NULL,claim_token=NULL,claim_until=NULL WHERE id=?',(task_status,now,task['id']))
            self.event(db,doc['task_id'],doc['project_id'],'document_'+action,actor,json.dumps({'document_id':doc['id'],'revision':doc['revision'],'feedback':feedback}))
            return self.document(db,doc['id'],True)
