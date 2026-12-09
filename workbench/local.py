"""Same agent operations against an explicitly selected local DB, without a server."""
from urllib.parse import parse_qs,unquote,urlsplit
from .actors import agent_actor
from .errors import Problem
from .store import Store,is_truthy

def dispatch(database,method,path,data,actor,token=''):
    actor=agent_actor(actor);store=Store(database);url=urlsplit(path);parts=[unquote(p) for p in url.path.strip('/').split('/')];query={k:v[-1] for k,v in parse_qs(url.query).items()};body=data or {}
    try:
        if url.path=='/api/projects':
            return {'items':store.projects(compact=is_truthy(query.get('compact')))} if method=='GET' else store.save_project(body,actor)
        if len(parts)==4 and parts[:2]==['api','projects'] and parts[3]=='context' and method=='GET':return store.project_context(parts[2],query.get('sections').split(',') if query.get('sections') is not None else None)
        if len(parts)==3 and parts[:2]==['api','projects'] and method=='PATCH':return store.save_project(body,actor,parts[2])
        if url.path=='/api/milestones':return {'items':store.milestones(query)} if method=='GET' else store.save_milestone(body,actor)
        if len(parts)==3 and parts[:2]==['api','milestones']:
            return store.milestone_detail(parts[2]) if method=='GET' else store.save_milestone(body,actor,parts[2])
        if url.path=='/api/tasks':return {'items':store.listing(query)} if method=='GET' else store.create_task(body,actor,token)
        if url.path=='/api/claim-next' and method=='POST':return store.claim(body,actor)
        if url.path=='/api/tasks/next' and method=='POST':return store.next_task(body,actor)
        if url.path=='/api/tasks/ready-queue' and method=='GET':return store.ready_queue(query)
        if url.path=='/api/tasks/batch' and method=='POST':return store.batch_create_tasks(body,actor,token)
        if len(parts)>=3 and parts[:2]==['api','tasks']:
            key=parts[2]
            if len(parts)==3:return store.detail(key) if method=='GET' else store.update_task(key,body,actor,token)
            if method=='POST' and parts[3]=='dispatches':return store.record_dispatch(key,body,actor)
            if method=='POST' and parts[3]=='delivery':return store.record_delivery(key,body,actor,token,False)
            if method=='POST' and parts[3]=='comments':return store.comment(key,body,actor)
            if method=='POST' and parts[3] in ('claim','heartbeat','release','transfer'):return store.claim(body,actor,key,token,parts[3])
        if url.path=='/api/documents':return {'items':store.list_documents(query)} if method=='GET' else store.save_document(body,actor,token=token)
        if len(parts)>=3 and parts[:2]==['api','documents']:
            if len(parts)==4 and parts[3]=='diff' and method=='GET':return store.diff_document(parts[2],query)
            if len(parts)==3:return store.document_detail(parts[2]) if method=='GET' else store.save_document(body,actor,parts[2],token)
            if method=='POST' and parts[3]=='reviews':return store.review_document(parts[2],body,actor,token,human=False)
        if url.path=='/api/artifacts':return {'items':store.list_artifacts(query)} if method=='GET' else store.save_artifact(body,actor,token)
        if len(parts)==3 and parts[:2]==['api','artifacts'] and method=='GET':return store.artifact_detail(parts[2])
        if url.path=='/api/search' and method=='GET':return store.search_content(query)
        if url.path=='/api/audit' and method=='GET':return store.audit(query)
        if url.path=='/api/events' and method=='GET':
            items=store.events(query.get('after',0),query.get('project_id'));return {'items':items,'next_cursor':items[-1]['id'] if items else int(query.get('after',0))}
        if url.path=='/api/export' and method=='GET':return store.export()
        raise Problem(404,'Unsupported local agent operation')
    except Problem as error:raise RuntimeError(f'HTTP {error.status}: {error.message}') from None
