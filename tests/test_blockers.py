import json
import sqlite3
import unittest
from unittest.mock import patch

import test_store_regressions

from workbench import mcp
from workbench.blockers import CAUSES
from workbench.store import Problem, Store


class Blockers(unittest.TestCase):
    setUp = test_store_regressions.StoreCase.setUp
    def task(self, **data) -> dict:
        return self.store.create_task(
            {'project_id': 'app', 'title': 'Work', 'status': 'blocked', 'blocker': self.blocker(), **data}, 'human')

    def blocker(self, cause: str = 'custom', owner: str = 'agent', **resolution) -> dict:
        return {'cause': cause, 'reason': 'Specific cause\n' + 'custom detail ' * 500,
            'resolution': {'owner': owner, 'action': 'Perform the next step', **resolution}}

    def test_all_causes_round_trip_in_lists_details_exports_and_audit(self) -> None:
        for cause in CAUSES:
            with self.subTest(cause=cause):
                b=self.blocker(cause)
                task=self.task(blocker=b)
                self.assertEqual(task['blocker']['reason'],b['reason'].strip())
                self.assertEqual(self.store.detail(task['id'])['blocker'],task['blocker'])
                self.assertEqual(self.store.listing({'q':task['id']})[0]['blocker'],task['blocker'])
                event=self.store.detail(task['id'])['events'][0]
                self.assertEqual(json.loads(event['body'])['blocker'],task['blocker'])
        self.assertIn('blocker',self.store.export()['tasks'][0])
    def test_legacy_migration_is_repeatable_and_does_not_guess(self) -> None:
        task=self.task()
        with sqlite3.connect(self.path) as db:
            db.execute('DROP TRIGGER status_mark')
            db.execute('ALTER TABLE tasks DROP COLUMN blocker')
        migrated=Store(self.path)
        self.assertIsNone(migrated.detail(task['id'])['blocker'])
        self.assertIsNone(Store(self.path).detail(task['id'])['blocker'])
        updated=migrated.update_task(task['id'],{'version':task['version'],'title':'Legacy edit'},'agent','')
        self.assertIsNone(updated['blocker'])
    def test_resolution_owner_and_safe_references(self) -> None:
        dep=self.task(status='ready')
        b=self.blocker('dependency','dependency_owner',task_id=dep['id'].lower(),url='https://example.com/check')
        task=self.task(depends_on=[dep['id']],blocker=b)
        self.assertEqual((task['blocker']['resolution']['task_id'], task['blocked_by']), (dep['id'], [dep['id']]))
        for owner in ('user','external_party','shared'):
            b=self.blocker(owner=owner,**({'user_action':'Approve the access request'} if owner=='shared' else {}))
            self.assertEqual(self.task(blocker=b)['blocker']['resolution']['owner'],owner)
    def test_bench_309_kevin_question_fields_are_stored_and_checked(self) -> None:
        question={'kind':'access_or_login','recommendation':'Approve the read-only key','options':['Approve','Decline']}
        task=self.task(blocker=self.blocker(owner='user',**question))
        resolution=task['blocker']['resolution']
        self.assertEqual({k:resolution[k] for k in ('kind','recommendation','options')},question)
        self.assertNotIn('confirmed_by',resolution)
        plain=self.task(blocker=self.blocker(owner='user'))
        self.assertNotIn('kind',plain['blocker']['resolution'])
        invalid=[self.blocker(owner='user',kind='nonsense',recommendation='x',options=['a','b']),
            self.blocker(owner='user',kind='hands_on',recommendation='x',options=['a']*5),
            self.blocker(owner='user',kind='hands_on',recommendation='x',options=[' ','b']),
            self.blocker(owner='user',kind='hands_on',recommendation='x',options=['a'*201,'b']),
            self.blocker(owner='agent',kind='hands_on'), self.blocker(owner='agent',recommendation='x'),
            self.blocker(owner='agent',options=['a','b']), self.blocker(owner='user',confirmed_by='worker'), ]
        for b in invalid:
            with self.subTest(blocker=b), self.assertRaises(Problem):
                self.task(blocker=b)
        self.assertEqual([item['id'] for item in self.store.listing({})],[task['id'],plain['id']])
    def test_bench_309_agents_cannot_put_kevin_on_a_block(self) -> None:
        held = self.task(status='ready', blocker=None)
        claim = self.store.claim({}, 'worker', held['id'])
        for blocker in (self.blocker(owner='user'), self.blocker(owner='shared', user_action='Click')):
            item = {'project_id': 'app', 'title': 'New', 'status': 'blocked', 'blocker': blocker}
            parked = {'to_status': 'blocked', 'blocker': blocker}
            edit = {'version': claim['version'], 'status': 'blocked', 'blocker': blocker}
            for write, args in ((self.store.create_task, (item, 'agent')),
                (self.store.batch_create_tasks, ({'tasks': [item]}, 'agent')),
                (self.store.update_task, (held['id'], edit, 'worker', claim['claim_token'])),
                (self.store.claim, (parked, 'worker', held['id'], claim['claim_token'], 'release')), ):
                with self.subTest(write=write.__name__), self.assertRaisesRegex(Problem, 'file_question') as refused:
                    write(*args)
                self.assertEqual(refused.exception.status, 403)
        self.assertEqual([task['id'] for task in self.store.listing({})], [held['id']])
        legacy = self.store.create_task(item, 'human')
        stored = self.store.create_task({**item, 'status': 'ready'}, 'human')
        for again in ({'status': 'blocked'}, {'status': 'blocked', 'blocker': stored['blocker']}):
            with self.subTest(again=again), self.assertRaisesRegex(Problem, 'file_question'):
                self.store.update_task(stored['id'], {'version': stored['version'], **again}, 'agent', '')
        edited = self.store.update_task(legacy['id'], {'version': legacy['version'], 'title': 'Edited'}, 'agent', '')
        self.assertEqual(edited['blocker'], legacy['blocker'])
    def test_bench_309_blocker_read_back_is_accepted_by_update(self) -> None:
        task=self.task(blocker=self.blocker(owner='user',kind='hands_on',recommendation='Run it',options=['Yes','No']))
        updated=self.store.update_task(task['id'],{'version':task['version'],'blocker':task['blocker']},'agent','')
        self.assertEqual(updated['blocker']['resolution']['kind'],'hands_on')
    def test_invalid_objects_roll_back(self) -> None:
        invalid = [{}, self.blocker(cause='nonsense'), self.blocker(owner='nonsense'), self.blocker(owner='shared'),
            self.blocker(url='javascript:alert(1)'), self.blocker(url='https://user:secret@example.com'),
            self.blocker(task_id='APP-999'), self.blocker(user_action='misleading user ask')]
        for b in invalid:
            with self.subTest(blocker=b), self.assertRaises(Problem):
                self.task(blocker=b)
        self.assertEqual(self.store.listing({}),[])
    def test_bench_441_only_a_wait_for_a_release_alone_is_marked_in_lists_and_details(self) -> None:
        ships,live={'action':'ships with next self-deploy'},{'kind':'commit_live','project':'app','commit':'abc1234'}
        dep,done=self.task(status='ready')['id'],{**live,'kind':'finished_live','proof':'x','open_check':True}
        cases=[(self.blocker('release'),'',True),(self.blocker('dependency',**ships),'',False),
               (self.blocker('dependency',condition=live),'',True),(self.blocker('dependency'),'',False),
               (self.blocker('verification',condition=done),'',True),
               (self.blocker(condition=live),'',False),(self.blocker('verification',condition=live),'',False),
               (self.blocker('user_input',condition=done),'',False),(self.blocker('release',task_id=dep),'',False),
               (self.blocker('release'),"labels='[\"needs-kevin\"]'",False),
               (self.blocker(condition={'kind':'hold_cleared','label':'hold'}),'',False),
               (self.blocker('release','user',**ships),'',False),
               (self.blocker('release','shared',user_action='Tap'),'',False),
               (self.blocker('release'),"blocker=json_set(blocker,'$.keeps_coming_back',json('true'))",False),
               (self.blocker('release'),"kevin_hold='{\"placed_by\":\"bullpen\"}'",False)]
        for wait,stored,marked in cases:
            with self.subTest(wait['cause'],resolution=wait['resolution'],stored=stored):
                key=self.task(blocker=wait)['id']
                with self.store.transaction() as db:
                    db.execute(f"UPDATE tasks SET {stored or 'version=version'} WHERE id=?",(key,))
                row=next(task for task in self.store.listing({'view':'list'}) if task['id']==key)
                self.assertEqual((self.store.detail(key)['waits_for_release'],row['waits_for_release']),(marked,)*2)
        named=self.task(blocker=self.blocker('release',task_id=dep))['id']
        with self.store.transaction() as db:
            db.execute('DELETE FROM dependencies WHERE task_id=?',(named,))
        waiting=self.task(blocker=self.blocker('release'),depends_on=[dep])['id']
        self.assertEqual([self.store.detail(key)['waits_for_release'] for key in (named,waiting)],[False]*2)
        data,marks=self.store.dashboard({}),sum(marked for _,_,marked in cases)
        self.assertEqual((data['wip']['blocked_by_owner']['release'],data['burndown']['left_out']['release']),(marks,)*2)
    @patch('workbench.kevin_list.REFUSE_WITHOUT_REASON',True)
    @patch('workbench.store.refuse_agent_kevin_blocker',new=lambda *_: None)
    def test_fencing_versions_audit_and_clear(self) -> None:
        task=self.task(status='ready')
        claim=self.store.claim({},'worker',task['id'])
        data={'version':claim['version'],'status':'blocked','blocker':self.blocker(owner='user')}
        self.assertRaises(Problem, self.store.update_task, task['id'], data, 'other', '')
        result=self.store.update_task(task['id'],data,'worker',claim['claim_token'])
        self.assertFalse(result['claim_active'])
        self.assertNotIn('claim_token',result)
        event=self.store.detail(task['id'])['events'][-1]
        self.assertEqual(json.loads(event['body'])['blocker'],result['blocker'])
        self.assertRaises(Problem, self.store.update_task, task['id'], data, 'worker', '')
        clear={'version':result['version'],'blocker':None,'status':'ready'}
        answer={'message_id':812,'words':'Yes'}
        review={'reviewer':'opus-review','verdict':'pass','reference':'PR 1','commit':'abc1234'}
        live={'off_kevin_list':{'live':{'commit':'abc1234','live':'200','review':review}}}
        for change in ({},{'blocker':self.blocker()},{'off_kevin_list':{'withdrawn':' '}},live,
                       {'off_kevin_list':{'answer':{**answer,'message_id':'chat'}}}):
            with self.subTest(bench_391=change), self.assertRaises(Problem):
                self.store.update_task(task['id'],{**clear,**change},'worker','')
        answered={**clear,'off_kevin_list':{'answer':answer}}
        self.assertIsNone(self.store.update_task(task['id'],answered,'worker','')['blocker'])
        self.assertIn('kevin_wait_lifted',[event['kind'] for event in self.store.detail(task['id'])['events']])
        asked={'project_id':'app','title':'Work','status':'blocked','blocker':self.blocker(owner='user'),
               'result':'abc1234'}
        shipped=self.store.create_task(asked,'agent')['id']
        receipt={'commit_sha':'abc1234','branch':'main','health_status':'healthy'}
        self.store.record_delivery(shipped,receipt,'human',human=True)
        self.assertEqual(self.store.update_task(shipped,{'version':1,'status':'ready',**live},'worker','')['status'],
                         'ready')
    def test_mcp_schema_and_mapping(self) -> None:
        for name in ('create_task','update_task'):
            schema=next(t for t in mcp.TOOLS if t['name']==name)['inputSchema']['properties']['blocker']
            self.assertIn('custom',schema['properties']['cause']['enum'])
        data={'id':'APP-1','version':2,'blocker':self.blocker(),'claim_token':'private'}
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('update_task',data)
            request.assert_called_once_with('PATCH','/api/tasks/APP-1',{'version':2,'blocker':data['blocker']},'private')

    def http(self) -> object:
        from test_http import HTTP

        http = HTTP()
        http.setUp()
        self.addCleanup(http.tearDown)
        http.call('POST','/api/projects',{'id':'app','name':'App'})
        return http

    def test_http_create_update_and_static_delivery(self) -> None:
        http = self.http()
        status,_,task=http.call('POST','/api/tasks',{'project_id':'app','title':'Blocked','status':'blocked','blocker':self.blocker(owner='dependency_owner')})
        self.assertEqual(status,201)
        self.assertEqual(task['blocker']['resolution']['owner'],'dependency_owner')
        status,_,changed=http.call('PATCH','/api/tasks/'+task['id'],{'version':task['version'],'blocker':self.blocker(owner='external_party')})
        self.assertEqual(status,200)
        self.assertEqual(changed['blocker']['resolution']['owner'],'external_party')
        status,_headers,body=http.call('GET','/blockers.js',auth=False)
        self.assertEqual((status,b'Why it' in body),(200,True))
        secret,ask='wbt_'+'a1'*20,{'project_id':'app','title':'Ask','status':'blocked','blocker':self.blocker(owner='user')}
        for sent in ({},{'off_kevin_list':{'answer':{'message_id':'chat','words':'Blue '+secret,secret:'x'*20000}}}):
            with patch('workbench.store.refuse_agent_kevin_blocker'):
                key=http.call('POST','/api/tasks',ask)[2]['id']
            clear={'version':1,'status':'ready','blocker':None,**sent}
            status,_,answered=http.call('PATCH','/api/tasks/'+key,clear,extra={'X-Agent':'bullpen'})
            self.assertEqual((status,answered['status'],answered['blocker']),(200,'ready',None))
            lifted=json.loads(next(e['body'] for e in http.server.store.detail(key)['events']
                                   if e['kind']=='kevin_wait_lifted'))
            self.assertEqual((lifted['without_reason'],len(lifted.get('sent','')),secret in json.dumps(lifted)),
                             (True,8000 if sent else 0,False))

    def park(self, owner: str, route: str, reason: str = 'Test line budget exceeded',
             waits_on: str = 'external_party') -> dict:
        task=self.task(status='ready')
        claim=self.store.claim({},owner,task['id'])
        blocker = self.blocker(owner=waits_on) | {'reason': reason}
        if route=='release':
            return self.store.claim({'to_status':'blocked','blocker':blocker},owner,task['id'],
                                    claim['claim_token'],'release')
        data={'version':claim['version'],'status':'blocked','blocker':blocker}
        return self.store.update_task(task['id'],data,owner,claim['claim_token'])

    def test_bench_137_bench_229_count_policy_blocks_once_across_resume_and_completion(self) -> None:
        http = self.http()
        self.store=http.server.store
        for route in ('release','update'):
            with self.subTest(route=route):
                parked=self.park('agent-one',route)
                status,_,claim=http.call('POST',f"/api/tasks/{parked['id']}/claim",{'reason':'keg-stamper tapped',
                    'off_kevin_list':{'answer':{'message_id':'cmsg_0123456789abcdef','words':'Tapped'}}})
                self.assertEqual((status,claim['status'],claim['blocker']),(200,'in_progress',None))
                status,_,done=http.call('PATCH','/api/tasks/'+parked['id'],
                                        {'version':claim['version'],'status':'done','result':'Shipped.'},
                                        extra={'X-Claim-Token':claim['claim_token']})
                self.assertEqual((status,done['status']),(200,'done'))
                events=self.store.detail(parked['id'])['events']
                self.assertNotIn('completed_retroactively',[e['kind'] for e in events])
                resumed=next(e for e in events if e['kind']=='claim_resumed')
                self.assertEqual(resumed['actor'],'agent-one')
                body=json.loads(resumed['body'])
                self.assertEqual((body['from'],body['reason']),('blocked','keg-stamper tapped'))

        self.park('agent-one','update','Product assertion failed')
        status,_,report=http.call('GET','/api/okr/test-restrictions')
        self.assertEqual((status,report['blocked'],report['observed']),(200,2,3))

    def test_bench_400_parker_records_and_closes_its_own_agent_wait_without_claiming_again(self) -> None:
        receipt={'commit_sha':'a'*40,'branch':'main','release_id':'r','health_status':'healthy','summary':'s',
                 'evidence':'e'}
        dep=self.task(status='ready')['id']
        cases=(('agent','agent-one',{},True),('agent','other',{},False),('user','agent-one',{},False),
               ('shared','agent-one',{},False),('agent','agent-one',{'labels':['security']},False),
               ('agent','agent-one',{'labels':['needs-kevin']},False),('agent','agent-one',{'labels':['hold']},False),
               ('agent','agent-one',{'depends_on':[dep]},False))
        for owner,actor,extra,allowed in cases:
            with self.subTest(owner=owner,actor=actor,extra=extra):
                parked=self.park('agent-one','update')
                wait=self.blocker(owner=owner,**({} if owner=='agent' else {'user_action':'Tap'}))
                parked=self.store.update_task(parked['id'],{'version':parked['version'],'blocker':wait,**extra},
                                              'agent-one' if owner=='agent' else 'human','')
                done={'version':parked['version'],'status':'done','result':'Shipped.'}
                self.assertRaises(Problem,self.store.update_task,parked['id'],done,actor,'')
                if not allowed:
                    self.assertRaises(Problem,self.store.record_delivery,parked['id'],receipt,actor)
                    continue
                self.store.record_delivery(parked['id'],receipt,actor)
                self.assertEqual(self.store.update_task(parked['id'],done,actor,'')['status'],'done')
                kinds=[e['kind'] for e in self.store.detail(parked['id'])['events']]
                self.assertEqual((kinds.count('claim'),'completed_retroactively' in kinds),(1,False))

    @patch('workbench.kevin_list.REFUSE_WITHOUT_REASON',True)
    @patch('workbench.store.refuse_agent_kevin_blocker',new=lambda *_: None)
    def test_bench_137_blocked_ticket_refuses_claims_beyond_its_parking_owner(self) -> None:
        other=self.park('worker','release',waits_on='user')
        dep=self.task(status='ready')
        waiting=self.park('worker','update',waits_on='user')
        self.store.save_project({'id':'idle','name':'Idle','status':'paused','status_reason':'Later'},'human')
        idle=self.task(project_id='idle')['id']
        steps={'owner':'shared','user_action':'Tap'}
        linked=({**steps,'task_id':dep['id']},{'owner':'user','task_id':idle})
        for hidden in ({'depends_on':[dep['id']]},*({'blocker':self.blocker(**link)} for link in linked)):
            with self.subTest(bench_391_hidden=hidden), self.assertRaises(Problem):
                self.store.update_task(waiting['id'],{'version':waiting['version'],**hidden},'worker','')
        paper={'project_id':'app','task_id':waiting['id'],'title':'Notes','content':'Found','kind':'research'}
        for routine in (True,None):
            doc=self.store.save_document({**paper,'title':f'Notes {routine}'},'worker')
            sent={'action':'submit','version':1,'revision':1,'routine':routine}
            self.store.review_document(doc['id'],sent,'worker','')
            self.assertEqual(self.store.detail(waiting['id'])['blocker']['resolution']['owner'],'user')
        move={'version':self.store.detail(waiting['id'])['version'],'depends_on':[dep['id']],
              'off_kevin_list':{'withdrawn':'It waits on the other ticket first'}}
        self.store.update_task(waiting['id'],move,'worker','')
        reblocked=self.park('worker','release')
        requeued=self.store.update_task(reblocked['id'],{'version':reblocked['version'],'status':'ready'},'human','')
        self.store.update_task(
            reblocked['id'],{'version':requeued['version'],'status':'blocked','blocker':self.blocker()},'human','')
        for name,task,actor in (('other agent',other,'intruder'),('unfinished dependency',waiting,'worker'),
                                ('human re-blocked',reblocked,'worker')):
            with self.subTest(name), self.assertRaises(Problem) as refused:
                self.store.claim({'reason':'blocker resolved'},actor,task['id'])
            self.assertEqual(refused.exception.status,409)
            self.assertEqual(self.store.detail(task['id'])['status'],'blocked')
        self.assertRaises(Problem, self.store.claim, {'reason':'bench 391'},'worker',other['id'])
        reason={'reason':'bench 391','off_kevin_list':{'withdrawn':'Not needed'}}
        self.assertEqual(self.store.claim(reason,'worker',other['id'])['status'],'in_progress')
