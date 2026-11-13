"""Exercise real HTTP parsing and routing without opening network sockets."""
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from workbench.server import Handler
from workbench.store import Store

class Socket:
    def __init__(self,request):self.input=io.BytesIO(request);self.output=bytearray()
    def makefile(self,*args):return self.input
    def sendall(self,data):self.output.extend(data)

class QuietHandler(Handler):
    def log_message(self,*args):pass

class HTTP(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.server=SimpleNamespace(store=Store(Path(self.directory.name)/'db.sqlite'))
    def tearDown(self):self.directory.cleanup()

    def call(self,method,path,body=None,auth=True,extra=None):
        headers={'Host':'localhost','Connection':'close'}
        if auth:headers.update({'X-Agent':'agent-one'})
        headers.update(extra or {})
        raw=json.dumps(body).encode() if body is not None else b''
        if raw:headers['Content-Length']=str(len(raw))
        request=(method+' '+path+' HTTP/1.0\r\n'+''.join(k+': '+v+'\r\n' for k,v in headers.items())+'\r\n').encode()+raw
        socket=Socket(request)
        QuietHandler(socket,('127.0.0.1',1234),self.server)
        head,content=bytes(socket.output).split(b'\r\n\r\n',1)
        status=int(head.split()[1])
        return status,head.decode(),json.loads(content) if b'application/json' in head else content

    def test_full_workflow_and_secret_redaction(self):
        self.assertEqual(self.call('GET','/api/projects',auth=False)[0],200)
        self.assertEqual(self.call('GET','/readyz',auth=False)[0],200)
        status,_,project=self.call('POST','/api/projects',{'id':'map','name':'MatchaMap','locations':{'mac':'/code/map'}})
        self.assertEqual(status,201)
        self.assertEqual(project.get('active_tasks'),0)
        status,_,task=self.call('POST','/api/tasks',{'project_id':project['id'],'title':'Add offline cache','status':'ready','acceptance':'Saved cafes open offline'})
        self.assertEqual(status,201)
        status,_,projects=self.call('GET','/api/projects')
        self.assertEqual(status,200)
        map_p=next(p for p in projects['items'] if p['id']=='map')
        self.assertEqual(map_p['active_tasks'],1)
        status,_,claim=self.call('POST','/api/claim-next',{'project_id':'map'})
        self.assertEqual(status,200)
        status,_,_=self.call('PATCH','/api/tasks/'+task['id'],{'version':claim['version'],'status':'done','result':'Saved cafes work offline'},extra={'X-Claim-Token':claim['claim_token']})
        self.assertEqual(status,200)
        status,_,projects=self.call('GET','/api/projects')
        self.assertEqual(status,200)
        map_p=next(p for p in projects['items'] if p['id']=='map')
        self.assertEqual(map_p['active_tasks'],0)
        export=self.call('GET','/api/export')[2]
        self.assertNotIn(claim['claim_token'],json.dumps(export))
        self.assertEqual(export['tasks'][0]['status'],'done')

    def test_browser_without_key_and_csrf_header(self):
        self.assertEqual(self.call('GET','/api/projects',auth=False)[0],200)
        self.assertEqual(self.call('POST','/api/projects',{'id':'app','name':'App'},auth=False)[0],403)
        self.assertEqual(self.call('POST','/api/projects',{'id':'app','name':'App'},auth=False,extra={'X-Workbench-Request':'1'})[0],201)
        self.assertEqual(self.call('GET','/app.js',auth=False)[0],200)
        self.assertEqual(self.call('GET','/navigation.js',auth=False)[0],200)
        self.assertEqual(self.call('GET','/../../data/access-key',auth=False)[0],404)
        html=self.call('GET','/',auth=False)[2]
        self.assertNotIn(b'id="login"',html)
        self.assertNotIn(b'Sign out',html)
        self.assertIn(b'id="review-badge"',html)
        self.assertIn(b'href="/?view=reviews"',html)
        app=self.call('GET','/app.js',auth=False)[2]
        self.assertIn(b'Needs attention (reviews)',app)
        self.assertIn(b'Waiting on tasks or prerequisites',app)

    def test_review_count_tracks_cross_project_queue(self):
        first_project=self.call('POST','/api/projects',{'id':'app','name':'App'})[2]
        second_project=self.call('POST','/api/projects',{'id':'web','name':'Web'})[2]
        first=self.call('POST','/api/tasks',{'project_id':first_project['id'],'title':'Review app change','status':'ready'})[2]
        second=self.call('POST','/api/tasks',{'project_id':second_project['id'],'title':'Review web change','status':'ready'})[2]
        self.assertEqual(self.call('GET','/api/review-count',auth=False)[2],{'count':0})
        self.assertEqual(self.call('PATCH','/api/tasks/'+first['id'],{'version':first['version'],'status':'review'})[0],200)
        self.assertEqual(self.call('PATCH','/api/tasks/'+second['id'],{'version':second['version'],'status':'review'})[0],200)
        self.assertEqual(self.call('GET','/api/review-count',auth=False)[2],{'count':2})
        self.assertEqual(self.call('PATCH','/api/tasks/'+first['id'],{'version':2,'status':'done','result':'Reviewed and accepted.'})[0],403)
        self.assertEqual(self.call('POST','/api/tasks/'+first['id']+'/review',{'version':2,'action':'approve'},auth=False,extra={'X-Workbench-Request':'1'})[0],200)
        self.assertEqual(self.call('GET','/api/review-count',auth=False)[2],{'count':1})

    def test_mixed_review_queue_groups_documents_across_projects_and_filters(self):
        app=self.call('POST','/api/projects',{'id':'app','name':'App'})[2]
        web=self.call('POST','/api/projects',{'id':'web','name':'Web'})[2]
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Review implementation','status':'ready'})[2]
        doc=self.call('POST','/api/documents',{'task_id':task['id'],'title':'Implementation notes','content':'Evidence'})[2]
        self.call('POST','/api/documents/'+doc['id']+'/reviews',{'action':'submit','version':doc['version'],'revision':doc['revision']})
        proposal=self.call('POST','/api/documents',{'project_id':'web','kind':'proposal','title':'Decision brief','content':'Compare options'})[2]
        self.call('POST','/api/documents/'+proposal['id']+'/reviews',{'action':'submit','version':1,'revision':1})
        status,_,queue=self.call('GET','/api/reviews',auth=False)
        self.assertEqual(status,200);self.assertEqual(len(queue['items']),2)
        grouped=next(item for item in queue['items'] if item['task'])
        self.assertEqual(grouped['kind'],'task+documents');self.assertEqual(grouped['task']['id'],task['id'])
        self.assertEqual(grouped['documents'][0]['id'],doc['id']);self.assertEqual(grouped['documents'][0]['revision'],1)
        standalone=next(item for item in queue['items'] if item['kind']=='document')
        self.assertIsNone(standalone['task']);self.assertEqual(standalone['project_name'],'Web')
        self.assertEqual(self.call('GET','/api/reviews?project_id=app',auth=False)[2]['items'],[grouped])
        self.assertEqual(self.call('GET','/api/review-count',auth=False)[2],{'count':2})

    def test_task_review_decisions_are_human_only_reasoned_and_audited(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Reject unsafe change','status':'ready'})[2]
        self.call('PATCH','/api/tasks/'+task['id'],{'version':task['version'],'status':'review'})
        body={'action':'reject','feedback':'The migration plan would overwrite existing user data.','version':2}
        self.assertEqual(self.call('POST','/api/tasks/'+task['id']+'/review',body)[0],403)
        self.assertEqual(self.call('POST','/api/tasks/'+task['id']+'/review',{'action':'reject','version':2},auth=False,extra={'X-Workbench-Request':'1'})[0],400)
        status,_,rejected=self.call('POST','/api/tasks/'+task['id']+'/review',body,auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200);self.assertEqual(rejected['status'],'cancelled');self.assertIn('existing user data',rejected['result'])
        events=self.call('GET','/api/events?project_id=app',auth=False)[2]['items']
        decision=next(event for event in events if event['kind']=='review_decided')
        self.assertEqual(json.loads(decision['body'])['feedback'],body['feedback'])
        audit=self.call('GET','/api/audit?project_id=app',auth=False)[2]['items']
        self.assertTrue(any(item['kind']=='review_decided' for item in audit))

    def test_task_approval_and_request_changes_use_explicit_state_transitions(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Review feature','status':'ready'})[2]
        self.call('PATCH','/api/tasks/'+task['id'],{'version':task['version'],'status':'review'})
        status,_,changed=self.call('POST','/api/tasks/'+task['id']+'/review',{'version':2,'action':'request_changes','feedback':'Please add a rollback test.'},auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200);self.assertEqual(changed['status'],'ready')
        self.assertTrue(any(json.loads(event['body']).get('feedback')=='Please add a rollback test.' for event in self.call('GET','/api/events?project_id=app',auth=False)[2]['items'] if event['kind']=='review_decided'))
        self.call('PATCH','/api/tasks/'+task['id'],{'version':changed['version'],'status':'review'})
        status,_,approved=self.call('POST','/api/tasks/'+task['id']+'/review',{'version':changed['version']+1,'action':'approve'},auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200);self.assertEqual(approved['status'],'done');self.assertTrue(approved['result'])

    def test_document_rejection_keeps_revision_feedback_and_audit_event(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        doc=self.call('POST','/api/documents',{'project_id':'app','kind':'proposal','title':'Plan','content':'Revision one'})[2]
        submitted=self.call('POST','/api/documents/'+doc['id']+'/reviews',{'action':'submit','version':1,'revision':1})[2]
        reject={'action':'reject','feedback':'This proposal omits the required recovery path.','version':submitted['version'],'revision':1}
        self.assertEqual(self.call('POST','/api/documents/'+doc['id']+'/reviews',reject)[0],403)
        status,_,result=self.call('POST','/api/documents/'+doc['id']+'/reviews',reject,auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200);self.assertEqual(result['status'],'rejected')
        self.assertEqual(result['reviews'][-1]['revision'],1);self.assertEqual(result['reviews'][-1]['action'],'reject')
        self.assertEqual(result['reviews'][-1]['feedback'],reject['feedback'])
        events=self.call('GET','/api/events?project_id=app',auth=False)[2]['items']
        self.assertTrue(any(event['kind']=='document_reject' and reject['feedback'] in event['body'] for event in events))

    def test_blocked_and_review_counts_and_filters_are_distinct(self):
        project=self.call('POST','/api/projects',{'id':'app','name':'App'})[2]
        blocked=self.call('POST','/api/tasks',{'project_id':project['id'],'title':'Wait for dependency','status':'blocked'})[2]
        review=self.call('POST','/api/tasks',{'project_id':project['id'],'title':'Review submitted work','status':'ready','work_type':'proposal'})[2]
        self.assertEqual(self.call('PATCH','/api/tasks/'+review['id'],{'version':review['version'],'status':'review'})[0],200)
        self.call('POST','/api/tasks',{'project_id':project['id'],'title':'Other ready task','status':'ready'})
        self.assertEqual(self.call('GET','/api/task-counts')[2]['counts'],{'blocked':1,'ready':1,'review':1})
        self.assertEqual([task['id'] for task in self.call('GET','/api/tasks?status=blocked')[2]['items']],[blocked['id']])
        self.assertEqual([task['id'] for task in self.call('GET','/api/tasks?status=review')[2]['items']],[review['id']])
        self.assertEqual(self.call('GET','/api/task-counts?project_id=app&work_type=proposal')[2]['counts'],{'review':1})
        self.assertEqual(self.call('GET','/api/task-counts?q=dependency')[2]['counts'],{'blocked':1})

    def test_document_review_http_session_and_export(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Propose options','work_type':'proposal','status':'ready'})[2]
        status,_,doc=self.call('POST','/api/documents',{'task_id':task['id'],'title':'Options','content':'# Recommendation\nUse option A.'})
        self.assertEqual(status,201)
        submitted=self.call('POST','/api/documents/'+doc['id']+'/reviews',{'version':1,'revision':1,'action':'submit'})[2]
        action={'version':submitted['version'],'revision':1,'action':'approve','feedback':'Looks good'}
        self.assertEqual(self.call('POST','/api/documents/'+doc['id']+'/reviews',action)[0],403)
        self.assertEqual(len(self.call('GET','/api/documents?status=in_review&work_type=proposal')[2]['items']),1)
        status,_,approved=self.call('POST','/api/documents/'+doc['id']+'/reviews',action,auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200)
        self.assertEqual(approved['status'],'approved')
        export=self.call('GET','/api/export')[2]
        self.assertEqual(export['schema_version'],11)
        self.assertEqual(export['documents'][0]['reviews'][-1]['actor'],'human')
        self.assertEqual(export['documents'][0]['revisions'][0]['content'],doc['content'])
        detail=self.call('GET','/api/tasks/'+task['id'])[2]
        self.assertEqual(detail['documents'][0]['id'],doc['id'])

    def test_project_memory_and_binary_download_routes(self):
        import base64
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        status,_,doc=self.call('POST','/api/documents',{'project_id':'app','kind':'memory','title':'Convention','content':'Use the pinned runtime.'})
        self.assertEqual(status,201)
        self.assertEqual(self.call('GET','/api/projects/app/context')[2]['memories'][0]['id'],doc['id'])
        payload=b'\x00binary artifact\xff'
        status,_,artifact=self.call('POST','/api/artifacts',{'project_id':'app','filename':'report.bin','content_base64':base64.b64encode(payload).decode()})
        self.assertEqual(status,201)
        status,head,content=self.call('GET','/api/artifacts/'+artifact['id']+'/download')
        self.assertEqual(status,200);self.assertEqual(content,payload);self.assertIn('attachment;',head)
        self.assertEqual(self.call('GET','/api/artifacts/'+artifact['id']+'/download',auth=False)[0],200)

    def test_invalid_inputs(self):
        self.assertEqual(self.call('GET','/api')[0],200)
        meta=self.call('GET','/api/meta')[2]
        self.assertIn('proposal',meta['work_types'])
        self.assertIn('wont_do',meta['cancellation_resolutions'])
        self.assertEqual(self.call('GET','/api/tasks?limit=oops')[0],400)
        self.assertEqual(self.call('POST','/api/tasks',[])[0],400)
        self.assertEqual(self.call('POST','/api/session',{'token':'wrong'},auth=False,extra={'X-Workbench-Request':'1'})[0],404)

    def test_wont_do_and_priority_patch_over_http(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        status,_,task=self.call('POST','/api/tasks',{'project_id':'app','title':'Evaluate metric','status':'ready','priority':2})
        self.assertEqual(status,201)
        status,_,p0=self.call('PATCH','/api/tasks/'+task['id'],{'version':task['version'],'priority':0},auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200)
        self.assertEqual(p0['priority'],0)
        status,_,cancelled=self.call('PATCH','/api/tasks/'+task['id'],{
            'version':p0['version'],
            'status':'cancelled',
            'cancellation':{'resolution':'wont_do','reason':'Unsupported by upstream API'}
        },auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200)
        self.assertEqual(cancelled['status'],'cancelled')
        self.assertEqual(cancelled['cancellation'],{'resolution':'wont_do','reason':'Unsupported by upstream API'})

    def test_next_task_endpoint(self):
        self.call('POST','/api/projects',{'id':'app','name':'App','locations':{'local':'/code/app'},'instructions':'Follow instructions'})
        t1 = self.call('POST','/api/tasks',{'project_id':'app','title':'First task','status':'ready','priority':1})[2]
        t2 = self.call('POST','/api/tasks',{'project_id':'app','title':'Second task','status':'ready','priority':0})[2]

        # Standalone claim next -> picks higher priority t2 (priority 0)
        status,_,res = self.call('POST','/api/tasks/next',{'project_id':'app'})
        self.assertEqual(status,200)
        self.assertIsNone(res['completed_task'])
        self.assertIsNotNone(res['next_task'])
        self.assertEqual(res['next_task']['id'],t2['id'])
        self.assertEqual(res['next_task']['priority'],0)
        self.assertEqual(res['next_task']['project']['locations'],{'local':'/code/app'})
        self.assertEqual(res['next_task']['project']['instructions'],'Follow instructions')
        t2_token = res['next_task']['claim_token']
        t2_ver = res['next_task']['version']

        # Atomic complete t2 + claim t1
        status,_,res2 = self.call('POST','/api/tasks/next',{
            'complete_current':{
                'id':t2['id'],
                'version':t2_ver,
                'claim_token':t2_token,
                'result':'T2 finished cleanly'
            },
            'project_id':'app'
        })
        self.assertEqual(status,200)
        self.assertEqual(res2['completed_task']['id'],t2['id'])
        self.assertEqual(res2['completed_task']['status'],'done')
        self.assertEqual(res2['next_task']['id'],t1['id'])
        self.assertEqual(res2['next_task']['status'],'in_progress')

        # Complete t1 with queue exhausted
        t1_token = res2['next_task']['claim_token']
        t1_ver = res2['next_task']['version']
        status,_,res3 = self.call('POST','/api/tasks/next',{
            'complete_current':{
                'id':t1['id'],
                'version':t1_ver,
                'claim_token':t1_token,
                'result':'T1 finished cleanly'
            },
            'project_id':'app'
        })
        self.assertEqual(status,200)
        self.assertEqual(res3['completed_task']['id'],t1['id'])
        self.assertEqual(res3['completed_task']['status'],'done')
        self.assertIsNone(res3['next_task'])

    def test_interrupted_endpoint_and_claim_checkpoint(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Recover work','status':'ready','priority':1})[2]
        claim=self.call('POST','/api/tasks/'+task['id']+'/claim',{})[2]
        status,_,checkpoint=self.call('POST','/api/tasks/'+task['id']+'/checkpoint',
            {'worktree_path':'/tmp/bench','git_branch':'task/bench','last_commit_sha':'abc','progress_summary':'Implementing recovery'},
            extra={'X-Claim-Token':claim['claim_token']})
        self.assertEqual(status,200)
        self.assertEqual(checkpoint['checkpoint']['last_commit_sha'],'abc')
        with self.server.store.transaction() as db:
            old=time.time()-301
            db.execute('UPDATE tasks SET updated_at=? WHERE id=?',(old,task['id']))
            db.execute("UPDATE events SET created_at=? WHERE task_id=? AND kind IN ('claim','checkpoint')",(old,task['id']))
        self.assertEqual(self.call('GET','/api/tasks/interrupted?project_id=app')[2]['items'][0]['id'],task['id'])
        recovered=self.call('POST','/api/tasks/'+task['id']+'/claim',{'reason':'Resume saved checkpoint.'})[2]
        self.assertEqual(recovered['checkpoint']['worktree_path'],'/tmp/bench')

    def test_schedules_api_endpoints_and_manual_trigger(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'ops','name':'Ops'})

        # POST /api/schedules creates and validates schedule
        status,_,sched=self.call('POST','/api/schedules',{
            'project_id':'app',
            'title':'Daily backup check',
            'description':'Verify offsite snapshots.',
            'acceptance':'Snapshots verified.',
            'priority':1,
            'labels':['backup','ops'],
            'recurrence':{'kind':'daily','time':'02:00'}
        })
        self.assertEqual(status,201)
        self.assertEqual(sched['id'],'APP-S1')
        self.assertEqual(sched['priority'],1)
        self.assertTrue(sched['enabled'])

        # Validation error on invalid recurrence or priority
        bad_status,_,_=self.call('POST','/api/schedules',{
            'project_id':'app',
            'title':'Bad schedule',
            'priority':3,
            'recurrence':{'kind':'interval','hours':4}
        })
        self.assertEqual(bad_status,400)

        # Create a second paused schedule
        status,_,paused=self.call('POST','/api/schedules',{
            'project_id':'ops',
            'title':'Ops cleanup',
            'priority':2,
            'enabled':False,
            'interval_hours':12
        })
        self.assertEqual(status,201)
        self.assertFalse(paused['enabled'])

        # GET /api/schedules with filters
        all_items=self.call('GET','/api/schedules')[2]['items']
        self.assertEqual([s['id'] for s in all_items],['APP-S1','OPS-S1'])
        app_only=self.call('GET','/api/schedules?project_id=app')[2]['items']
        self.assertEqual([s['id'] for s in app_only],['APP-S1'])
        enabled_only=self.call('GET','/api/schedules?enabled=true')[2]['items']
        self.assertEqual([s['id'] for s in enabled_only],['APP-S1'])
        paused_only=self.call('GET','/api/schedules?enabled=false')[2]['items']
        self.assertEqual([s['id'] for s in paused_only],['OPS-S1'])

        # PATCH /api/schedules/{id} updates template, recurrence, and enabled/paused state
        status,_,updated=self.call('PATCH','/api/schedules/APP-S1',{
            'version':sched['version'],
            'title':'Daily backup check v2',
            'recurrence':{'kind':'interval','hours':6},
            'enabled':False
        })
        self.assertEqual(status,200)
        self.assertEqual(updated['title'],'Daily backup check v2')
        self.assertFalse(updated['enabled'])
        self.assertEqual(updated['status'],'paused')
        self.assertEqual(updated['recurrence']['hours'],6)

        # POST /api/schedules/{id}/trigger manually spawns a ready task and records audit log
        status,_,trig=self.call('POST','/api/schedules/APP-S1/trigger',{})
        self.assertEqual(status,201)
        self.assertEqual(trig['task']['status'],'ready')
        self.assertEqual(trig['task']['priority'],1)
        self.assertEqual(trig['task']['title'],'Daily backup check v2')
        self.assertEqual(trig['schedule']['last_task_id'],trig['task']['id'])

        # GET /api/schedules/{id} returns schedule with history
        status,_,detail=self.call('GET','/api/schedules/APP-S1')
        self.assertEqual(status,200)
        self.assertEqual(detail['last_task_id'],trig['task']['id'])
        self.assertEqual(len(detail['history']),1)
        self.assertEqual(detail['history'][0]['id'],trig['task']['id'])

        # Audit log records schedule_triggered event referencing schedule ID and spawned task ID
        audit=self.call('GET','/api/audit?project_id=app&event_type=schedule')[2]['items']
        self.assertEqual(len(audit),1)
        self.assertEqual(audit[0]['task_id'],trig['task']['id'])
        self.assertEqual(audit[0]['metadata']['schedule_id'],'APP-S1')
        self.assertEqual(audit[0]['metadata']['task_id'],trig['task']['id'])

    def test_stats_endpoint_global_and_project_scoped(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'ops','name':'Ops'})

        t1=self.call('POST','/api/tasks',{'project_id':'app','title':'Ship API','status':'ready','priority':0,'work_type':'planned'})[2]
        t2=self.call('POST','/api/tasks',{'project_id':'app','title':'Blocked task','status':'blocked','priority':1,'work_type':'research','blocker':{'cause':'external_system','reason':'Downstream outage','resolution':{'owner':'external_party','action':'Wait for status page green'}}})[2]
        t3=self.call('POST','/api/tasks',{'project_id':'ops','title':'Cancelled task','status':'cancelled','priority':3,'work_type':'experimental','cancellation':{'resolution':'wont_do','reason':'No longer needed'}})[2]

        claimed=self.call('POST','/api/tasks/'+t1['id']+'/claim',{})[2]
        self.call('POST','/api/tasks/'+t1['id']+'/dispatches',{'machine':'mac','coordinator':'antigravity','model':'gemini-2.5-pro','effort':'medium','phase':'implementation'})
        self.call('PATCH','/api/tasks/'+t1['id'],{'version':claimed['version'],'status':'done','result':'Shipped'},extra={'X-Claim-Token':claimed['claim_token']})

        status,_,global_stats=self.call('GET','/api/stats')
        self.assertEqual(status,200)
        self.assertIsNone(global_stats['project_id'])
        self.assertEqual(global_stats['total_tasks'],3)
        self.assertEqual(global_stats['completed_tasks'],1)
        self.assertEqual(global_stats['active_tasks'],1)
        self.assertEqual(global_stats['cancelled_tasks'],1)
        self.assertEqual(global_stats['completion_percent'],50.0)
        self.assertEqual(global_stats['by_status']['done'],1)
        self.assertEqual(global_stats['by_status']['blocked'],1)
        self.assertEqual(global_stats['by_status']['cancelled'],1)
        self.assertEqual(global_stats['by_priority']['P0'],1)
        self.assertEqual(global_stats['by_priority']['P1'],1)
        self.assertEqual(global_stats['by_priority']['P3'],1)
        self.assertEqual(global_stats['blockers']['total_blocked'],1)
        self.assertEqual(global_stats['blockers']['by_cause'].get('external_system'),1)
        self.assertEqual(global_stats['dispatches']['total_dispatches'],1)
        self.assertEqual(global_stats['dispatches']['by_model'].get('gemini-2.5-pro'),1)
        self.assertEqual(global_stats['dispatches']['by_coordinator'].get('antigravity'),1)
        self.assertEqual(global_stats['turnaround']['completed_with_duration'],1)
        self.assertIsNotNone(global_stats['turnaround']['average_seconds'])

        status,_,app_stats=self.call('GET','/api/stats?project_id=app')
        self.assertEqual(status,200)
        self.assertEqual(app_stats['project_id'],'app')
        self.assertEqual(app_stats['total_tasks'],2)
        self.assertEqual(app_stats['completed_tasks'],1)
        self.assertEqual(app_stats['cancelled_tasks'],0)
        self.assertEqual(app_stats['completion_percent'],50.0)

        missing_status,_,_=self.call('GET','/api/stats?project_id=nonexistent')
        self.assertEqual(missing_status,404)

if __name__=='__main__':unittest.main()
