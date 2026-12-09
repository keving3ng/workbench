"""Dependency-free HTTP API and human interface."""
import argparse
import json
import mimetypes
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, quote
from .actors import require_own_origin
from .auth import AuthSettings, AuthStore, LOGIN_GATE, identify, route_template, token_status_for, session_cookie, session_cookie_header, settings_from_environment
from .schema_version import MCP_SCHEMA_VERSION
from .statuses import STATES
from .waiting import wait_for_work
from .errors import Problem, string
from .store import Store, is_truthy, CANCELLATION_RESOLUTIONS
from .work_types import WORK_TYPES

STATIC = Path(__file__).parent / 'static'

class Handler(BaseHTTPRequestHandler):
    server_version = 'Workbench/1'

    def log_message(self, fmt, *args):
        # Avoid logging credentials or query strings.
        print(f'{self.address_string()} {self.command} {urlsplit(self.path).path}', flush=True)

    def send(self, status, data, content_type='application/json', headers=None):
        body = json.dumps(data).encode() if content_type=='application/json' else data
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        for k,v in (headers or {}).items():
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(body)

    def body(self,maximum=2*1024*1024):
        try:
            length = int(self.headers.get('Content-Length','0'))
            if not 0 < length <= maximum:
                raise Problem(400,'JSON body required; request exceeds the permitted size')
            data = json.loads(self.rfile.read(length))
            if not isinstance(data,dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeError):
            raise Problem(400,'Body must be a JSON object')

    def auth_settings(self):
        # Tests build the server without settings; they get the legacy-compatible default (mode off, no login).
        return getattr(self.server,'auth_settings',None) or AuthSettings()

    def authorize(self,path):
        """Set self.identity from the request's credential (BENCH-85) and record unauthenticated writes in warn mode."""
        settings = self.auth_settings()
        auth = AuthStore(self.server.store)
        self.identity = identify(self.headers,self.command,settings,auth)
        if self.command not in ('GET','HEAD') and not self.identity.authenticated and settings.mode=='warn':
            auth.record_unauthenticated_write(self.identity.actor,self.command,route_template(path))

    def handle_auth(self,path,method):
        """Login, logout, session status and token administration. Returns True when the request was answered."""
        settings = self.auth_settings()
        auth = AuthStore(self.server.store)
        if path=='/api/auth/login' and method=='POST':
            if not settings.login_configured:
                raise Problem(503,'Web sign-in is not configured on this server','login_not_configured')
            if not LOGIN_GATE.verify(self.body().get('password'),settings.password_hash):
                raise Problem(401,'Wrong password','login_failed')
            session = auth.create_session(settings.password_hash)
            self.send(200,{'signed_in':True},headers={'Set-Cookie':session_cookie_header(session,settings)})
            return True
        if path=='/api/auth/logout' and method=='POST':
            auth.end_session(session_cookie(self.headers,settings))
            self.send(200,{'signed_in':False},headers={'Set-Cookie':session_cookie_header('',settings,max_age=0)})
            return True
        if path=='/api/auth/info' and method=='GET':
            self.send(200,{'mode':settings.mode,'login_configured':settings.login_configured,'authenticated_since':auth.authenticated_since()})
            return True
        if not path.startswith('/api/auth/'):
            return False
        self.authorize(path)
        if path=='/api/auth/session' and method=='GET':
            identity = self.identity
            self.send(200,{'actor':identity.actor,'authenticated':identity.authenticated,'signed_in':identity.human_session,'mode':settings.mode,'login_configured':settings.login_configured})
            return True
        if path=='/api/auth/tokens' and method=='GET':
            # Migration status: metadata only. Kevin's session and his own MCP identities see every client;
            # any other token sees only its own rows (see token_status_for). Changes need the session.
            self.send(200,token_status_for(self.identity,auth.list_tokens(),auth.unauthenticated_writes()))
            return True
        if not self.identity.human_session:
            raise Problem(401,'Sign in to Workbench to manage tokens','login_required')
        parts = path.strip('/').split('/')
        if path=='/api/auth/sign-out-everywhere' and method=='POST':
            auth.end_all_sessions()
            self.send(200,{'signed_in':False},headers={'Set-Cookie':session_cookie_header('',settings,max_age=0)})
            return True
        if path=='/api/auth/tokens' and method=='POST':
            self.send(201,auth.mint_token(self.body(),self.identity.actor))
            return True
        if len(parts)==5 and parts[:3]==['api','auth','tokens'] and parts[4]=='revoke' and method=='POST':
            self.send(200,auth.revoke_token(parts[3],self.identity.actor))
            return True
        raise Problem(404,'Endpoint not found')

    def handle_request(self):
        try:
            path = urlsplit(self.path).path.rstrip('/') or '/'
            query = {k:v[-1] for k,v in parse_qs(urlsplit(self.path).query).items()}
            require_own_origin(self.headers,self.command)
            if self.command=='GET' and path in ('/healthz','/readyz'):
                with self.server.store.connect() as db:
                    db.execute('SELECT 1').fetchone()
                return self.send(200,{'status':'ok','service':'workbench','version':1})
            if self.command=='GET' and path!='/api' and not path.startswith('/api/'):
                name = {'/':'index.html','/app.js':'app.js','/navigation.js':'navigation.js','/blockers.js':'blockers.js','/diffview.js':'diffview.js','/recovery.js':'recovery.js','/reviewdecision.js':'reviewdecision.js','/style.css':'style.css','/favicon.svg':'favicon.svg','/favicon.ico':'favicon.ico'}.get(path)
                if name:
                    mime = {'favicon.svg':'image/svg+xml','favicon.ico':'image/x-icon'}.get(name) or mimetypes.guess_type(name)[0] or 'text/plain'
                    headers = {'Cache-Control':'public, max-age=86400'} if name in ('favicon.svg','favicon.ico') else None
                    return self.send(200,(STATIC/name).read_bytes(),mime,headers)
                raise Problem(404,'Not found')
            if self.handle_auth(path,self.command):
                return
            self.authorize(path)
            actor = string({'actor':self.identity.actor},'actor',required=True,limit=120)
            authenticated = self.identity.authenticated
            human = self.identity.human
            token = self.headers.get('X-Claim-Token','')
            store = self.server.store
            parts = path.strip('/').split('/')
            method = self.command
            if path=='/api/meta' and method=='GET':
                return self.send(200,{'name':'Workbench','version':1,'mcp_schema_version':MCP_SCHEMA_VERSION,'states':list(STATES),'cancellation_resolutions':list(CANCELLATION_RESOLUTIONS),'docs':'/api','milestone_states':['planned','active','done','cancelled'],'task_hierarchy':True,'task_model_selection':True,'dispatch_phases':['planning','implementation'],'work_types':WORK_TYPES,'document_kinds':['document','memory','proposal','research','decision'],'document_states':['published','draft','in_review','approved','answered','changes_requested','rejected'],'claim_lease_seconds':1800,'auth_mode':self.auth_settings().mode})
            if path=='/api' and method=='GET':
                return self.send(200,{'documentation':'See README.md and docs/agents.md in the Workbench repository','endpoints':[
                    'GET/POST /api/milestones','GET/PATCH /api/milestones/{id}','GET/POST /api/schedules','GET/PATCH /api/schedules/{id}','POST /api/schedules/{id}/trigger','GET/POST /api/projects (GET ?compact=true: id, name, active_tasks)','PATCH /api/projects/{id}','GET/POST /api/tasks','POST /api/tasks/batch',
                    'GET/PATCH /api/tasks/{id}','POST /api/claim-next','POST /api/tasks/next','POST /api/tasks/{id}/claim','GET /api/tasks/interrupted','GET /api/tasks/wait?project_id=...&timeout_s=60','GET /api/tasks/ready-queue?project_id=...&milestone_id=...&work_type=...',
                    'POST /api/tasks/{id}/heartbeat','POST /api/tasks/{id}/checkpoint','POST /api/tasks/{id}/release','POST /api/tasks/{id}/transfer','POST /api/tasks/{id}/comments','POST /api/tasks/{id}/dispatches','POST /api/tasks/{id}/delivery','POST /api/slates','GET /api/audit?before=0&project_id=...&event_type=dispatch',
                    'GET /api/reviews?project_id=...','GET /api/review-count','POST /api/tasks/{id}/review',
                    'GET /api/task-counts?project_id=...&q=...&work_type=...&milestone_id=...',
                    'GET /api/stats?project_id=...',
                    'GET /api/search?q=...&project_id=...&kind=...',
                    'GET /api/projects/{id}/context','GET/POST /api/artifacts','GET /api/artifacts/{id}/download','GET/POST /api/documents','GET/PATCH /api/documents/{id}','GET /api/documents/{id}/diff?from_revision=&to_revision=','POST /api/documents/{id}/reviews','GET /api/events?after=0&project_id=...','GET /api/export'],
                    'auth':['GET /api/auth/info (mode, authenticated_since cutover)','POST /api/auth/login','POST /api/auth/logout','GET /api/auth/session','GET /api/auth/tokens (session, claude-mac, codex-mac: all; other tokens: own rows)','POST /api/auth/tokens (signed-in human)','POST /api/auth/sign-out-everywhere (signed-in human)','POST /api/auth/tokens/{id}/revoke (signed-in human)'],
                    'headers':{'Authorization':'Bearer wbt_... agent token; the actor comes from the token','X-Agent':'agent name within the token scope','X-Claim-Token':'required for writes to claimed tasks'},
                    'concurrency':'PATCH requires version; claim-next is atomic; claim tokens are returned only to the claimant'})
            if path=='/api/projects':
                if method=='GET': return self.send(200,{'items':store.projects(compact=is_truthy(query.get('compact')))})
                if method=='POST': return self.send(201,store.save_project(self.body(),actor))
            if len(parts)==3 and parts[:2]==['api','projects'] and method=='PATCH':
                return self.send(200,store.save_project(self.body(),actor,parts[2]))
            if len(parts)==4 and parts[:2]==['api','projects'] and parts[3]=='context' and method=='GET':
                sections=query.get('sections')
                return self.send(200,store.project_context(parts[2],sections.split(',') if sections is not None else None))
            if path=='/api/artifacts':
                if method=='GET': return self.send(200,{'items':store.list_artifacts(query)})
                if method=='POST': return self.send(201,store.save_artifact(self.body(15*1024*1024),actor,token))
            if len(parts)>=3 and parts[:2]==['api','artifacts'] and method=='GET':
                if len(parts)==3:return self.send(200,store.artifact_detail(parts[2]))
                if len(parts)==4 and parts[3]=='download':
                    item=store.artifact_detail(parts[2],True)
                    return self.send(200,item['content'],'application/octet-stream',{'Content-Disposition':"attachment; filename*=UTF-8''"+quote(item['filename'],safe='')})
            if path=='/api/milestones':
                if method=='GET':return self.send(200,{'items':store.milestones(query)})
                if method=='POST':return self.send(201,store.save_milestone(self.body(),actor))
            if path=='/api/schedules':
                if method=='GET':return self.send(200,{'items':store.list_schedules(query)})
                if method=='POST':return self.send(201,store.create_schedule(self.body(),actor))
            if len(parts)>=3 and parts[:2]==['api','schedules']:
                if len(parts)==3:
                    if method=='GET':return self.send(200,store.get_schedule(parts[2]))
                    if method=='PATCH':return self.send(200,store.update_schedule(parts[2],self.body(),actor))
                if len(parts)==4 and parts[3]=='trigger' and method=='POST':
                    payload = self.body() if int(self.headers.get('Content-Length','0') or '0') > 0 else {}
                    return self.send(201,store.trigger_schedule(parts[2],actor,now=payload.get('now')))
            if path=='/api/review-count' and method=='GET':
                return self.send(200,{'count':store.review_count()})
            if path=='/api/reviews' and method=='GET':
                return self.send(200,{'items':store.review_queue(query)})
            if path=='/api/task-counts' and method=='GET':
                return self.send(200,{'counts':store.status_counts(query)})
            if path=='/api/stats' and method=='GET':
                return self.send(200,store.stats(query))
            if path=='/api/search' and method=='GET':
                return self.send(200,store.search_content(query))
            if len(parts)==3 and parts[:2]==['api','milestones']:
                if method=='GET':return self.send(200,store.milestone_detail(parts[2]))
                if method=='PATCH':return self.send(200,store.save_milestone(self.body(),actor,parts[2]))
            if path=='/api/tasks':
                if method=='GET': return self.send(200,{'items':store.listing(query),'limit':min(500,max(1,int(query.get('limit',100)))),'offset':max(0,int(query.get('offset',0)))})
                if method=='POST': return self.send(201,store.create_task(self.body(),actor,token,authenticated=authenticated))
            if path=='/api/documents':
                if method=='GET': return self.send(200,{'items':store.list_documents(query)})
                if method=='POST': return self.send(201,store.save_document(self.body(),actor,token=token))
            if len(parts)>=3 and parts[:2]==['api','documents']:
                if len(parts)==4 and parts[3]=='diff' and method=='GET': return self.send(200,store.diff_document(parts[2],query))
                if len(parts)==3:
                    if method=='GET': return self.send(200,store.document_detail(parts[2]))
                    if method=='PATCH': return self.send(200,store.save_document(self.body(),actor,parts[2],token))
                if len(parts)==4 and parts[3]=='reviews' and method=='POST':
                    return self.send(200,store.review_document(parts[2],self.body(),actor,token,human=human))
            if path=='/api/claim-next' and method=='POST':
                return self.send(200,store.claim(self.body(),actor))
            if path=='/api/tasks/next' and method=='POST':
                return self.send(200,store.next_task(self.body(),actor))
            if path=='/api/tasks/batch' and method=='POST':
                return self.send(201,store.batch_create_tasks(self.body(),actor,token,authenticated=authenticated))
            if path=='/api/tasks/wait' and method=='GET':
                return self.send(200,wait_for_work(store,query))
            if path=='/api/tasks/ready-queue' and method=='GET':
                return self.send(200,store.ready_queue(query))
            if path=='/api/tasks/interrupted' and method=='GET':
                return self.send(200,store.interrupted_tasks(query))
            if len(parts)>=3 and parts[:2]==['api','tasks']:
                key = parts[2]
                if len(parts)==3:
                    if method=='GET': return self.send(200,store.detail(key))
                    if method=='PATCH': return self.send(200,store.update_task(key,self.body(),actor,token))
                if len(parts)==4 and parts[3]=='review' and method=='POST':
                    return self.send(200,store.review_task(key,self.body(),actor,human=human))
                if len(parts)==4 and method=='POST':
                    if parts[3]=='dispatches':return self.send(201,store.record_dispatch(key,self.body(),actor))
                    if parts[3]=='delivery':return self.send(201,store.record_delivery(key,self.body(),actor,token,human))
                    if parts[3]=='checkpoint':return self.send(200,store.checkpoint(key,self.body(),actor,token))
                    if parts[3]=='comments': return self.send(201,store.comment(key,self.body(),actor))
                    if parts[3] in ('claim','heartbeat','release','transfer'):
                        return self.send(200,store.claim(self.body(),actor,key,token,parts[3]))
            if path=='/api/slates' and method=='POST':return self.send(201,store.record_slate(self.body(),actor))
            if path=='/api/audit' and method=='GET':return self.send(200,store.audit(query))
            if path=='/api/events' and method=='GET':
                items = store.events(query.get('after',0),query.get('project_id'))
                return self.send(200,{'items':items,'next_cursor':items[-1]['id'] if items else int(query.get('after',0))})
            if path=='/api/export' and method=='GET':return self.send(200,store.export())
            raise Problem(404,'Endpoint not found')
        except Problem as error:
            self.send(error.status,{'error':error.message,**({'code':error.code} if error.code else {}),**error.details})
        except (ConnectionError,BrokenPipeError):
            pass
        except Exception as error:
            print(f'Request failed: {type(error).__name__}',flush=True)
            self.send(500,{'error':'Internal error; inspect service logs'})

    do_GET = do_POST = do_PATCH = do_DELETE = handle_request

class ScheduleTicker:
    """Lightweight background timer invoking store.tick_schedules periodically."""
    def __init__(self, store, interval=30.0):
        self.store = store
        self.interval = max(0.05, float(interval))
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, name='workbench-scheduler', daemon=True)

    def start(self):
        if not self._thread.is_alive():
            self._thread.start()
        return self

    def stop(self, timeout=2.0):
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _run(self):
        while not self._stop_event.is_set():
            try:
                if not self.store.frozen():
                    self.store.tick_schedules()
            except Exception as error:
                print(f'Scheduler tick error: {type(error).__name__}: {error}', flush=True)
            self._stop_event.wait(self.interval)


def start_schedule_ticker(store, interval=None):
    tick_seconds = float(os.getenv('SCHEDULE_TICK_SECONDS', '30')) if interval is None else float(interval)
    return ScheduleTicker(store, interval=tick_seconds).start()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host',default=os.getenv('HOST','127.0.0.1'))
    parser.add_argument('--port',type=int,default=int(os.getenv('PORT','8402')))
    args = parser.parse_args()
    data = Path(os.getenv('DATA_DIR','./data'))
    data.mkdir(parents=True,exist_ok=True)
    server = ThreadingHTTPServer((args.host,args.port),Handler)
    server.store = Store(data/'workbench.db')
    server.auth_settings = settings_from_environment()
    if server.auth_settings.mode == 'enforce':
        AuthStore(server.store).record_cutover(server.auth_settings.mode)
    server.ticker = start_schedule_ticker(server.store)
    print(f'Workbench listening on http://{args.host}:{args.port}; auth mode {server.auth_settings.mode}; web login {"configured" if server.auth_settings.login_configured else "not configured"}',flush=True)
    server.serve_forever()

if __name__=='__main__':
    main()
