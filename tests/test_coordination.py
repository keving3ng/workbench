import json
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from workbench.store import Problem, Store


class Coordination(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App','locations':{'mac':'/code/app'}},'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def task(self, **values) -> dict:
        return self.store.create_task({'project_id':'app','title':'Ship a feature','status':'ready',**values},'human')

    def test_atomic_pickup(self) -> None:
        ticket=self.task()
        def attempt(index: int) -> dict | int:
            try:
                return self.store.claim({'project_id': 'app'}, f'agent-{index}')
            except Problem as error:
                return error.status

        with ThreadPoolExecutor(max_workers=12) as pool:
            results=list(pool.map(attempt,range(12)))
        winners=[result for result in results if isinstance(result,dict)]
        self.assertEqual(len(winners),1)
        self.assertEqual(winners[0]['id'],ticket['id'])
        self.assertEqual(winners[0]['project']['locations']['mac'],'/code/app')
        self.assertNotIn('claim_token',self.store.detail(ticket['id']))
        self.assertNotIn(winners[0]['claim_token'],json.dumps(self.store.events(0)))

    def test_expired_worker_cannot_finish_and_reclaim_fences_old_token(self) -> None:
        ticket=self.task()
        first=self.store.claim({},'first',ticket['id'])
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=0 WHERE id=?',(ticket['id'],))
        with self.assertRaises(Problem):
            self.store.update_task(ticket['id'],{'version':first['version'],'status':'done','result':'Finished'},'first',first['claim_token'])
        second=self.store.claim({'project_id':'app','reason':'The previous lease expired; taking over.'},'second')
        with self.assertRaises(Problem):
            self.store.update_task(
                ticket['id'],
                {'version': second['version'], 'status': 'done', 'result': 'Late finish'},
                'first',
                first['claim_token'],
            )
        completed = self.store.update_task(
            ticket['id'],
            {'version': second['version'], 'status': 'done', 'result': 'Implemented; reviewed diff'},
            'second',
            second['claim_token'],
        )
        self.assertEqual(completed['status'],'done')
        self.assertFalse(completed['claim_active'])
        self.assertEqual(completed['claim_owner'],'second')
        self.assertIsNone(completed.get('claim_token'))
        self.assertIsNone(completed.get('claim_until'))

    def test_dependency_blocks_pickup_and_prevents_cycles(self) -> None:
        first=self.task(status='needs_spec')
        second=self.task(depends_on=[first['id']])
        with self.assertRaises(Problem):
            self.store.claim({'project_id': 'app'}, 'agent')
        with self.assertRaises(Problem):
            self.store.update_task(first['id'],{'version':1,'depends_on':[second['id']]},'human','')
        self.store.update_task(first['id'],{'version':1,'status':'done','result':'Prerequisite complete'},'human','')
        self.assertEqual(self.store.claim({'project_id':'app'},'agent')['id'],second['id'])

    def test_optimistic_edits_and_idempotent_capture(self) -> None:
        first=self.task(idempotency_key='request-a')
        again=self.task(idempotency_key='request-a')
        self.assertEqual(first['id'],again['id'])
        self.store.update_task(first['id'],{'version':1,'title':'New title'},'human','')
        with self.assertRaises(Problem):
            self.store.update_task(first['id'], {'version': 1, 'title': 'Stale title'}, 'human', '')
        self.assertEqual(self.store.detail(first['id'])['title'],'New title')

    def test_heartbeat_release_and_comment_threads(self) -> None:
        ticket=self.task()
        claim=self.store.claim({},'agent',ticket['id'])
        renewed=self.store.claim({'lease_seconds':3600},'agent',ticket['id'],claim['claim_token'],'heartbeat')
        self.assertEqual(renewed['version'],claim['version'])
        self.assertGreater(renewed['claim_until'],claim['claim_until'])
        comment=self.store.comment(ticket['id'],{'body':'Need another agent to review the interface.'},'agent')
        self.store.comment(ticket['id'],{'body':'Reviewed.','reply_to':comment['id']},'reviewer')
        other=self.task()
        with self.assertRaises(Problem):
            self.store.comment(other['id'], {'body': 'Wrong ticket', 'reply_to': comment['id']}, 'reviewer')
        released=self.store.claim({'reason':'Handing off'},'agent',ticket['id'],claim['claim_token'],'release')
        self.assertEqual(released['status'],'ready')
        self.assertFalse(released['claim_active'])

    def test_requeued_stalled_task_keeps_checkpoint_for_successor(self) -> None:
        ticket=self.store.create_task({'project_id':'app','title':'Resume me','status':'ready','priority':2},'human')
        claim=self.store.claim({'project_id':'app','lease_seconds':60},'agent-a')
        self.store.checkpoint(
            ticket['id'],
            {'worktree_path': '/w/x', 'git_branch': 'task/x', 'last_commit_sha': 'abc123', 'step': 'Wire routes'},
            'agent-a',
            claim['claim_token'],
        )
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=? WHERE id=?', (time.time() - 5, ticket['id']))
        stalled=self.store.interrupted_tasks({'project_id':'app'})['items'][0]
        self.assertEqual(stalled['interruption_reason'], 'lease_expired')
        self.assertFalse(stalled['claim_active'])
        self.assertEqual(stalled['checkpoint']['git_branch'],'task/x')
        current=self.store.detail(ticket['id'])
        requeued=self.store.update_task(ticket['id'],{'version':current['version'],'status':'ready'},'human','')
        self.assertEqual(requeued['status'], 'ready')
        self.assertIsNone(requeued['claim_owner'])
        self.assertEqual(requeued['checkpoint']['last_commit_sha'],'abc123')
        self.assertEqual(self.store.interrupted_tasks({'project_id':'app'})['items'],[])
        successor=self.store.claim({'project_id':'app'},'agent-b')
        self.assertEqual(successor['checkpoint']['worktree_path'], '/w/x')
        self.assertEqual(successor['checkpoint']['step'], 'Wire routes')

    def test_bench_148_sweep_requeues_orphaned_claims_after_grace(self) -> None:
        orphan=self.task(title='Orphan')
        claim=self.store.claim({'lease_seconds':60},'claude-mac-lane',orphan['id'])
        self.store.checkpoint(orphan['id'],{'step':'halfway'},'claude-mac-lane',claim['claim_token'])
        busy=self.task(title='Still discussed')
        self.store.claim({'lease_seconds':60},'claude-mac-other',busy['id'])
        with self.store.transaction() as db:
            db.execute(
                'UPDATE tasks SET claim_until=?,updated_at=? WHERE id=?', (time.time()-50, time.time()-99, busy['id'])
            )
            db.execute('UPDATE events SET created_at=created_at-99 WHERE task_id=?',(busy['id'],))
        self.store.comment(busy['id'],{'body':'Is anyone on this?'},'reviewer')
        lease_end=self.store.detail(orphan['id'])['claim_until']
        with self.subTest('inside grace'):
            self.assertEqual(self.store.requeue_expired_claims(now=lease_end+7199),[])
            self.assertEqual(self.store.detail(orphan['id'])['status'],'in_progress')
        swept=self.store.requeue_expired_claims(now=lease_end+7201)
        with self.subTest('activity after expiry'):
            self.assertEqual([item['id'] for item in swept],[orphan['id']])
            self.assertEqual(self.store.detail(busy['id'])['claim_owner'],'claude-mac-other')
        with self.subTest('expired past grace'):
            requeued=self.store.detail(orphan['id'])
            self.assertEqual((requeued['status'],requeued['claim_owner'],requeued['claim_until']),('ready',None,None))
            events=[event for event in requeued['events'] if event['kind']=='claim_expired_requeued']
            body=json.loads(events[0]['body'])
            self.assertEqual((body['old_owner'],body['lease_expired_at']),('claude-mac-lane',lease_end))
            self.assertGreater(body['last_activity_at'],0)
            self.assertIn('claim',[event['kind'] for event in requeued['events']])
            self.assertEqual(self.store.your_actions({'project_id':'app'})['requeued_last_day'],1)
        with self.subTest('checkpoint preserved'):
            successor=self.store.claim({},'agent-b',orphan['id'])
            self.assertEqual(successor['checkpoint']['step'],'halfway')

    def test_priority_claim_recovery_requires_stall_reason_and_fences_old_agent(self) -> None:
        ticket=self.task(priority=1)
        first=self.store.claim({},'first',ticket['id'])
        with self.assertRaises(Problem):
            self.store.claim({}, 'second', ticket['id'])
        with self.assertRaises(Problem):
            self.store.claim({'reason': 'resume'}, 'second', ticket['id'])
        with self.store.transaction() as db:
            old=time.time()-301
            db.execute('UPDATE tasks SET updated_at=? WHERE id=?',(old,ticket['id']))
            db.execute("UPDATE events SET created_at=? WHERE task_id=? AND kind='claim'",(old,ticket['id']))
        second=self.store.claim({'reason':'Successor picked up the stale P1 claim.'},'second',ticket['id'])
        self.assertEqual(second['claim_owner'],'second')
        self.assertNotEqual(first['claim_token'],second['claim_token'])
        events=self.store.detail(ticket['id'])['events']
        recovery=json.loads(next(e['body'] for e in events if e['kind']=='claim_recovered'))
        self.assertEqual(
            recovery, {'old_owner': 'first', 'new_owner': 'second', 'reason': 'Successor picked up the stale P1 claim.'}
        )
        audited=self.store.audit({'event_type':'claim'})['items']
        self.assertTrue(any(e['kind']=='claim_recovered' and e['metadata']['old_owner']=='first' for e in audited))
        with self.assertRaises(Problem):
            self.store.update_task(ticket['id'],{'version':second['version'],'status':'done','result':'stale'},'first',first['claim_token'])

    def test_expired_claim_recovery_and_checkpoint_are_returned(self) -> None:
        ticket=self.task(priority=3)
        first=self.store.claim({},'first',ticket['id'])
        checkpoint = self.store.checkpoint(
            ticket['id'],
            {
                'worktree_path': '/tmp/task',
                'git_branch': 'fix/one',
                'last_commit_sha': 'abc123',
                'step': 'Ready to validate',
            },
            'first',
            first['claim_token'],
        )
        self.assertEqual(checkpoint['checkpoint']['step'],'Ready to validate')
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=0 WHERE id=?', (ticket['id'],))
        interrupted=self.store.interrupted_tasks({'project_id':'app'})['items']
        self.assertEqual(interrupted[0]['id'],ticket['id'])
        second=self.store.claim({'reason':'Expired lease; continuing from checkpoint.'},'second',ticket['id'])
        self.assertEqual(second['checkpoint']['worktree_path'],'/tmp/task')
        self.assertEqual(second['checkpoint']['git_branch'],'fix/one')
        self.assertEqual(second['checkpoint']['last_commit_sha'],'abc123')

    def test_only_p0_p1_can_be_recovered_before_expiry(self) -> None:
        ticket=self.task(priority=2)
        self.store.claim({},'first',ticket['id'])
        with self.store.transaction() as db:
            old=time.time()-301
            db.execute('UPDATE tasks SET updated_at=? WHERE id=?',(old,ticket['id']))
            db.execute("UPDATE events SET created_at=? WHERE task_id=? AND kind='claim'",(old,ticket['id']))
        with self.assertRaises(Problem):
            self.store.claim({'reason': 'attempt early recovery'}, 'second', ticket['id'])

    def test_claim_next_can_recover_stalled_priority_work_with_reason(self) -> None:
        ticket=self.task(priority=0)
        self.store.claim({},'first',ticket['id'])
        with self.store.transaction() as db:
            old=time.time()-301
            db.execute('UPDATE tasks SET updated_at=? WHERE id=?',(old,ticket['id']))
            db.execute("UPDATE events SET created_at=? WHERE task_id=? AND kind='claim'",(old,ticket['id']))
        recovered=self.store.claim({'project_id':'app','reason':'Taking over the stalled critical task.'},'second')
        self.assertEqual(recovered['id'],ticket['id'])
        self.assertEqual(recovered['claim_owner'],'second')

    def test_infrastructure_request_can_block_an_application_ticket(self) -> None:
        self.store.save_project({'id':'infra','name':'Keg'},'human')
        infra = self.store.create_task(
            {
                'project_id': 'infra',
                'title': 'Onboard application requirements',
                'status': 'ready',
                'labels': ['infrastructure'],
            },
            'human',
        )
        app=self.task(depends_on=[infra['id']])
        with self.assertRaises(Problem):
            self.store.claim({'project_id': 'app'}, 'app-agent')
        claim=self.store.claim({'project_id':'infra'},'keg-agent')
        self.store.comment(infra['id'],{'body':'Integration contract is ready.'},'keg-agent')
        self.store.update_task(
            infra['id'],
            {
                'version': claim['version'],
                'status': 'done',
                'result': 'Keg change complete; release reference recorded.',
            },
            'keg-agent',
            claim['claim_token'],
        )
        self.assertEqual(self.store.claim({'project_id':'app'},'app-agent')['id'],app['id'])

    def test_done_requires_evidence_and_backup_is_restorable(self) -> None:
        ticket=self.task()
        with self.assertRaises(Problem):
            self.store.update_task(ticket['id'], {'version': 1, 'status': 'done'}, 'human', '')
        self.store.backup(Path(self.directory.name)/'backup.db')
        restored=Store(Path(self.directory.name)/'backup.db')
        self.assertEqual(restored.detail(ticket['id'])['title'],ticket['title'])

    def test_schema_5_priority_migration_and_p0_p3_validation(self) -> None:
        import sqlite3
        p0=self.task(title='Urgent',priority=0)
        p1=self.task(title='High',priority=1)
        p2=self.task(title='Medium',priority=2)
        p3_legacy=self.task(title='Normal',priority=2)
        p4_legacy=self.task(title='Low',priority=3)
        with sqlite3.connect(self.store.path) as db:
            db.execute('DROP TRIGGER IF EXISTS task_priority_insert')
            db.execute('DROP TRIGGER IF EXISTS task_priority_update')
            db.execute('UPDATE tasks SET priority=3,version=2 WHERE id=?',(p3_legacy['id'],))
            db.execute('UPDATE tasks SET priority=4,version=4 WHERE id=?',(p4_legacy['id'],))
            db.execute('PRAGMA user_version=4')
        migrated=Store(self.store.path)
        self.assertEqual(migrated.detail(p0['id'])['priority'],0)
        self.assertEqual(migrated.detail(p1['id'])['priority'],1)
        self.assertEqual(migrated.detail(p2['id'])['priority'],2)
        self.assertEqual(migrated.detail(p3_legacy['id'])['priority'],2)
        self.assertEqual(migrated.detail(p3_legacy['id'])['version'],3)
        self.assertEqual(migrated.detail(p4_legacy['id'])['priority'],3)
        self.assertEqual(migrated.detail(p4_legacy['id'])['version'],5)
        default_task=migrated.create_task({'project_id':'app','title':'Default P2'},'human')
        self.assertEqual(default_task['priority'],2)
        legacy_mapped=migrated.create_task({'project_id':'app','title':'Legacy 4','legacy_priority':4},'human')
        self.assertEqual(legacy_mapped['priority'],3)
        updated_legacy=migrated.update_task(legacy_mapped['id'],{'version':1,'legacy_priority':3},'human','')
        self.assertEqual(updated_legacy['priority'],2)
        with self.assertRaises(Problem):
            migrated.create_task({'project_id':'app','title':'Invalid 4','priority':4},'human')
        with self.assertRaises(Problem):
            migrated.create_task({'project_id':'app','title':'Both','priority':2,'legacy_priority':3},'human')

    def test_schema_6_completed_at_backfill_and_sorting(self) -> None:
        import sqlite3
        first=self.task(title='B Task',priority=2)
        second=self.task(title='A Task',priority=1)
        unknown=self.task(title='C Unknown Done',priority=0,status='done',result='Imported done')
        first_done=self.store.update_task(first['id'],{'version':1,'status':'done','result':'Done first'},'human','')
        second_done=self.store.update_task(second['id'],{'version':1,'status':'done','result':'Done second'},'human','')
        self.assertIsNotNone(first_done['completed_at'])
        self.assertIsNotNone(second_done['completed_at'])
        edited=self.store.update_task(first['id'],{'version':first_done['version'],'title':'B Task Edited'},'human','')
        self.assertEqual(edited['completed_at'],first_done['completed_at'])
        with sqlite3.connect(self.store.path) as db:
            db.execute('DROP INDEX IF EXISTS task_completion')
            db.execute('ALTER TABLE tasks DROP COLUMN completed_at')
            db.execute("DELETE FROM events WHERE task_id=?", (unknown['id'],))
            db.execute('UPDATE tasks SET updated_at=100.0 WHERE id=?',(unknown['id'],))
            db.execute('PRAGMA user_version=5')
        migrated=Store(self.store.path)
        self.assertIsNotNone(migrated.detail(first['id'])['completed_at'])
        self.assertIsNotNone(migrated.detail(second['id'])['completed_at'])
        self.assertIsNone(migrated.detail(unknown['id'])['completed_at'])
        done_default=migrated.listing({'status':'done'})
        self.assertEqual([t['id'] for t in done_default],[second['id'],first['id'],unknown['id']])
        done_asc=migrated.listing({'status':'done','sort_by':'completed','sort_direction':'asc'})
        self.assertEqual([t['id'] for t in done_asc],[unknown['id'],first['id'],second['id']])
        by_title=migrated.listing({'status':'done','sort_by':'task','sort_direction':'asc'})
        self.assertEqual([t['id'] for t in by_title],[second['id'],first['id'],unknown['id']])
        by_priority_desc=migrated.listing({'status':'done','sort_by':'priority','sort_direction':'desc'})
        self.assertEqual([t['id'] for t in by_priority_desc],[first['id'],second['id'],unknown['id']])

    def test_schema_7_model_selection_validation_and_preservation(self) -> None:
        ticket=self.task(model_selection={
            'complexity':'complex',
            'separate_plan':True,
            'planning_model':'gpt-5.4',
            'implementation_model':'claude-opus-4-7',
            'rationale':'Cross-service migration'
        })
        self.assertEqual(ticket['model_selection'],{
            'complexity':'complex',
            'separate_plan':True,
            'planning_model':'gpt-5.4',
            'implementation_model':'claude-opus-4-7',
            'rationale':'Cross-service migration'
        })
        renamed=self.store.update_task(ticket['id'],{'version':1,'title':'Ship model selection'},'human','')
        self.assertEqual(renamed['model_selection']['planning_model'],'gpt-5.4')
        with self.assertRaises(Problem):
            self.store.update_task(ticket['id'],{'version':2,'model_selection':{
                'complexity':'bounded',
                'separate_plan':False,
                'planning_model':'gpt-5.4',
                'implementation_model':'gpt-5.4-mini'
            }},'human','')
        bounded=self.store.update_task(ticket['id'],{'version':2,'model_selection':{
            'complexity':'bounded',
            'separate_plan':False,
            'planning_model':None,
            'implementation_model':'gpt-5.4-mini',
            'rationale':'Single file fix'
        }},'human','')
        self.assertFalse(bounded['model_selection']['separate_plan'])
        self.assertIsNone(bounded['model_selection']['planning_model'])
        self.assertEqual(bounded['model_selection']['implementation_model'],'gpt-5.4-mini')
        cleared=self.store.update_task(ticket['id'],{'version':3,'model_selection':None},'human','')
        self.assertIsNone(cleared['model_selection'])

    def test_schema_8_cancellation_resolution_wont_do_and_legacy_compatibility(self) -> None:
        import sqlite3
        legacy=self.task(title='Legacy cancelled',status='cancelled')
        self.assertIsNone(legacy['cancellation'])
        wont_do=self.task(title='Unsupported API metric',status='cancelled',cancellation={
            'resolution':'wont_do',
            'reason':'Official API does not expose media_product_type for Instagram Login.'
        })
        self.assertEqual(wont_do['cancellation'],{
            'resolution':'wont_do',
            'reason':'Official API does not expose media_product_type for Instagram Login.'
        })
        with sqlite3.connect(self.store.path) as db:
            db.execute('ALTER TABLE tasks DROP COLUMN cancellation')
            db.execute('PRAGMA user_version=7')
        migrated=Store(self.store.path)
        self.assertEqual(migrated.schema_version,13)
        self.assertIsNone(migrated.detail(legacy['id'])['cancellation'])
        updated=migrated.update_task(legacy['id'],{'version':legacy['version'],'cancellation':{
            'resolution':'wont_do',
            'reason':'Intentionally not pursuing after docs review.'
        }},'human','')
        self.assertEqual(updated['cancellation']['resolution'],'wont_do')
        audit_items=migrated.audit({'project_id':'app'})['items']
        self.assertTrue(
            any(
                item['task_id'] == legacy['id']
                and item['metadata'].get('cancellation', {}).get('resolution') == 'wont_do'
                for item in audit_items
            )
        )
        reopened=migrated.update_task(legacy['id'],{'version':updated['version'],'status':'ready'},'human','')
        self.assertIsNone(reopened['cancellation'])
        with self.assertRaises(Problem):
            migrated.create_task(
                {
                    'project_id': 'app',
                    'title': 'Active with cancel',
                    'status': 'ready',
                    'cancellation': {'resolution': 'wont_do'},
                },
                'human',
            )
        with self.assertRaises(Problem):
            migrated.create_task(
                {
                    'project_id': 'app',
                    'title': 'Bad resolution',
                    'status': 'cancelled',
                    'cancellation': {'resolution': 'invalid'},
                },
                'human',
            )

    def test_schema_9_complexity_points_and_validation(self) -> None:
        import sqlite3
        task1 = self.task(title='Unrated task')
        self.assertIsNone(task1['complexity'])

        task2 = self.task(title='Rated task', complexity=7)
        self.assertEqual(task2['complexity'], 7)

        t_min = self.task(title='Min complexity', complexity=1)
        self.assertEqual(t_min['complexity'], 1)
        t_max = self.task(title='Max complexity', complexity=10)
        self.assertEqual(t_max['complexity'], 10)

        for bad in (0, 11, -1, 100, '5', True, False, 3.5):
            with self.assertRaises(Problem):
                self.store.create_task({'project_id':'app','title':'Bad complexity','complexity':bad},'human')

        updated = self.store.update_task(task1['id'], {'version': task1['version'], 'complexity': 4}, 'human', '')
        self.assertEqual(updated['complexity'], 4)

        cleared = self.store.update_task(task1['id'], {'version': updated['version'], 'complexity': None}, 'human', '')
        self.assertIsNone(cleared['complexity'])

        results = [t['id'] for t in self.store.listing({'complexity': 7})]
        self.assertIn(task2['id'], results)
        self.assertNotIn(task1['id'], results)

        with sqlite3.connect(self.store.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO tasks(id,project_id,number,title,description,acceptance,status,priority,labels,"
                    "created_by,created_at,updated_at,complexity) VALUES('APP-99','app',99,'t','d','a','ready',2,'[]',"
                    "'h',1,1,15)"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE tasks SET complexity=0 WHERE id=?", (task2['id'],))

        with sqlite3.connect(self.store.path) as db:
            db.execute('DROP TRIGGER IF EXISTS task_complexity_insert')
            db.execute('DROP TRIGGER IF EXISTS task_complexity_update')
            db.execute('ALTER TABLE tasks DROP COLUMN complexity')
            db.execute('PRAGMA user_version=8')
        migrated = Store(self.store.path)
        self.assertEqual(migrated.schema_version, 13)
        self.assertIsNone(migrated.detail(task1['id'])['complexity'])

    def test_bench95_every_change_records_updated_by(self) -> None:
        ticket=self.task(title='Attributed work')
        self.assertEqual(ticket['updated_by'],'human')
        key=ticket['id']
        def check(expected: str):
            self.assertEqual(self.store.detail(key)['updated_by'],expected)
            self.assertEqual(self.store.listing({'project_id':'app','compact':'true'})[0]['updated_by'],expected)
            hit=self.store.search_content({'q':'Attributed','kind':'tasks'})['items'][0]
            self.assertEqual((hit['updated_by'],hit['updated_at']),(expected,self.store.detail(key)['updated_at']))
        steps = [
            ('agent-a', lambda v: self.store.update_task(key, {'version': v, 'description': 'edited'}, 'agent-a', '')),
            ('kevin', lambda v: self.store.update_task(key, {'version': v, 'priority': 1}, 'kevin', '')),
            (
                'kevin',
                lambda v: self.store.update_task(
                    key,
                    {
                        'version': v,
                        'status': 'blocked',
                        'blocker': {
                            'cause': 'user_input',
                            'reason': 'Waiting',
                            'resolution': {'owner': 'user', 'action': 'Decide'},
                        },
                    },
                    'kevin',
                    '',
                ),
            ),
            ('agent-b', lambda v: self.store.update_task(key, {'version': v, 'status': 'ready'}, 'agent-b', '')),
            ('bot', lambda v: self.store.claim({}, 'bot', key)),
        ]
        for actor,change in steps:
            with self.subTest(actor=actor):
                result=change(self.store.detail(key)['version'])
                check(actor)
        self.store.checkpoint(key,{'step':'halfway'},'bot',result['claim_token'])
        check('bot')

    def test_bench95_updated_by_migration_keeps_existing_rows_null(self) -> None:
        ticket=self.task()
        with sqlite3.connect(self.store.path) as db:
            db.execute('ALTER TABLE tasks DROP COLUMN updated_by')
        migrated=Store(self.store.path)
        self.assertIsNone(migrated.detail(ticket['id'])['updated_by'])
        migrated.update_task(ticket['id'],{'version':ticket['version'],'title':'Renamed'},'kevin','')
        self.assertEqual(migrated.detail(ticket['id'])['updated_by'],'kevin')

    def test_next_task_complete_current_atomic_with_unblocking(self) -> None:
        t1 = self.task(title='Prerequisite task')
        t2 = self.task(title='Dependent task', depends_on=[t1['id']])
        claim1 = self.store.claim({'project_id': 'app'}, 'agent-1')
        self.assertEqual(claim1['id'], t1['id'])

        res = self.store.next_task({
            'complete_current': {
                'id': t1['id'],
                'version': claim1['version'],
                'claim_token': claim1['claim_token'],
                'result': 'Prerequisite done with verified evidence',
                'complexity': 5
            },
            'project_id': 'app'
        }, 'agent-1')

        self.assertIsNotNone(res['completed_task'])
        self.assertEqual(res['completed_task']['id'], t1['id'])
        self.assertEqual(res['completed_task']['status'], 'done')
        self.assertEqual(res['completed_task']['result'], 'Prerequisite done with verified evidence')
        self.assertEqual(res['completed_task']['complexity'], 5)

        self.assertIsNotNone(res['next_task'])
        self.assertEqual(res['next_task']['id'], t2['id'])
        self.assertEqual(res['next_task']['status'], 'in_progress')

    def test_bughunt_next_task_complete_current_indexes_result_for_search(self) -> None:
        ticket = self.task(title='Searchable work')
        claimed = self.store.claim({}, 'agent-1', ticket['id'])
        self.store.next_task({'complete_current': {
            'id': ticket['id'], 'version': claimed['version'], 'claim_token': claimed['claim_token'],
            'result': 'Shipped the zebracorn exporter',
        }}, 'agent-1')
        found = self.store.search_content({'q': 'zebracorn'})['items']
        self.assertEqual([item['id'] for item in found], [ticket['id']])

    def test_bench_274_renaming_a_task_moves_its_comments_to_the_new_title_in_search(self) -> None:
        ticket = self.task(title='Aardvark rollout')
        comment = self.store.comment(ticket['id'], {'body': 'Checked the logs'}, 'agent-1')
        self.store.update_task(ticket['id'], {'title': 'Zebracorn rollout', 'version': ticket['version']}, 'human', '')

        def comment_hits(query: str) -> list:
            items = self.store.search_content({'q': query, 'kind': 'comments'})['items']
            return [item['comment_id'] for item in items]

        self.assertEqual(comment_hits('Zebracorn'), [comment['id']])
        self.assertEqual(comment_hits('Aardvark'), [])

    def test_bughunt_parent_filter_matches_task_ids_in_any_case(self) -> None:
        parent = self.task(title='Parent')
        child = self.task(title='Child', parent_id=parent['id'])
        listed = self.store.listing({'parent_id': parent['id'].lower()})
        self.assertEqual([item['id'] for item in listed], [child['id']])

    def test_next_task_concurrency_and_fencing(self) -> None:
        t1 = self.task(title='Fenced task')
        claim1 = self.store.claim({'project_id': 'app'}, 'agent-fence')

        with self.assertRaises(Problem) as ctx:
            self.store.next_task({
                'complete_current': {
                    'id': t1['id'],
                    'version': claim1['version'] + 99,
                    'claim_token': claim1['claim_token'],
                    'result': 'Finished'
                }
            }, 'agent-fence')
        self.assertEqual(ctx.exception.status, 409)

        with self.assertRaises(Problem) as ctx:
            self.store.next_task({
                'complete_current': {
                    'id': t1['id'],
                    'version': claim1['version'],
                    'claim_token': 'wrong-token',
                    'result': 'Finished'
                }
            }, 'agent-fence')
        self.assertEqual(ctx.exception.status, 409)

        self.store.save_document(
            {'project_id': 'app', 'task_id': t1['id'], 'title': 'Draft plan', 'content': 'Draft', 'kind': 'proposal'},
            'agent-fence',
            token=claim1['claim_token'],
        )
        v_after_doc = self.store.detail(t1['id'])['version']
        with self.assertRaises(Problem) as ctx:
            self.store.next_task({
                'complete_current': {
                    'id': t1['id'],
                    'version': v_after_doc,
                    'claim_token': claim1['claim_token'],
                    'result': 'Finished'
                }
            }, 'agent-fence')
        self.assertEqual(ctx.exception.status, 409)
        self.assertIn('Finish document reviews', ctx.exception.message)

        t_single = self.task(title='Single ready task')
        def race(idx: int) -> dict:
            return self.store.next_task({'project_id': 'app'}, f'worker-{idx}')
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(race, range(8)))
        claimed_tasks = [o['next_task'] for o in outcomes if o['next_task'] is not None]
        exhausted = [o for o in outcomes if o['next_task'] is None]
        self.assertEqual(len(claimed_tasks), 1)
        self.assertEqual(claimed_tasks[0]['id'], t_single['id'])
        self.assertEqual(len(exhausted), 7)

    def test_cross_project_milestones_scope_validation_and_progress(self) -> None:
        for key, name in [('api', 'API'), ('ops', 'Ops')]:
            self.store.save_project({'id': key, 'name': name}, 'human')
        milestone = self.store.save_milestone(
            {'project_id': 'app', 'project_ids': ['api'], 'title': 'Shared outcome'}, 'human'
        )
        self.assertEqual(set(milestone['project_ids']), {'app', 'api'})
        first = self.store.create_task(
            {'project_id': 'app', 'title': 'App work', 'status': 'ready', 'milestone_id': milestone['id']}, 'human'
        )
        second = self.store.create_task(
            {'project_id': 'api', 'title': 'API work', 'status': 'ready', 'milestone_id': milestone['id']}, 'human'
        )
        self.assertEqual({m['id'] for m in self.store.milestones({'project_id': 'api'})}, {milestone['id']})
        detail = self.store.milestone_detail(milestone['id'])
        self.assertEqual({t['id'] for t in detail['tasks']}, {first['id'], second['id']})
        self.assertEqual(detail['progress']['total_tickets'], 2)
        with self.assertRaises(Problem):
            self.store.create_task(
                {'project_id': 'ops', 'title': 'Out of scope', 'status': 'ready', 'milestone_id': milestone['id']},
                'human',
            )
        with self.assertRaises(Problem):
            self.store.save_milestone({'version': milestone['version'], 'project_ids': []}, 'human', milestone['id'])

    def test_bench_228_milestone_progress_counts_every_ticket_in_scope(self) -> None:
        for key, name in [('api', 'API'), ('ops', 'Ops')]:
            self.store.save_project({'id': key, 'name': name}, 'human')
        milestone = self.store.save_milestone({'project_id': 'app', 'project_ids': ['api'], 'title': 'Launch'}, 'human')
        other = self.store.save_milestone({'project_id': 'app', 'title': 'Later'}, 'human')
        parent = self.task(title='Parent with its own work', milestone_id=milestone['id'])
        finished = self.task(title='Finished child', parent_id=parent['id'])
        self.task(title='Open child', parent_id=parent['id'])
        dropped = self.task(title='Dropped', milestone_id=milestone['id'])
        shipped = self.task(title='Shipped', milestone_id=milestone['id'])
        elsewhere = self.task(title='Other milestone', milestone_id=other['id'])
        self.task(title='Own project, no milestone')
        self.store.create_task({'project_id': 'api', 'title': 'Linked, no milestone', 'status': 'ready'}, 'human')
        self.store.create_task({'project_id': 'ops', 'title': 'Unlinked project', 'status': 'ready'}, 'human')
        for ticket, status in [(finished, 'done'), (shipped, 'done'), (dropped, 'cancelled'), (elsewhere, 'done')]:
            self.store.update_task(
                ticket['id'], {'version': ticket['version'], 'status': status, 'result': 'closed'}, 'human', ''
            )
        progress = self.store.milestone_detail(milestone['id'])['progress']
        self.assertEqual(
            {key: progress[key] for key in ('total_tickets', 'done', 'cancelled', 'remaining', 'percent')},
            {'total_tickets': 7, 'done': 2, 'cancelled': 1, 'remaining': 4, 'percent': 33},
        )
        closed = self.store.save_milestone({'version': other['version'], 'status': 'done'}, 'human', other['id'])
        self.assertEqual((closed['progress']['total_tickets'], closed['progress']['remaining']), (1, 0))

    def _assert_milestone_listing(self, project_milestone_id: str) -> None:
        self.assertEqual({m['id'] for m in self.store.milestones({})}, {project_milestone_id, 'I-M1', 'I-M2'})
        self.assertEqual({m['id'] for m in self.store.milestones({'project_id': 'api'})}, {'I-M1'})
        self.assertEqual(
            {m['id'] for m in self.store.milestones({'project_id': 'app'})}, {project_milestone_id, 'I-M1'}
        )
        self.assertEqual({m['id'] for m in self.store.milestones({'scope': 'workspace'})}, {'I-M1', 'I-M2'})
        self.assertEqual({m['id'] for m in self.store.milestones({'scope': 'project'})}, {project_milestone_id})
        self.assertEqual(self.store.milestones({'project_id': 'ops'}), [])
        with self.assertRaises(Problem):
            self.store.milestones({'scope': 'galaxy'})

    def test_workspace_initiative_spans_projects_without_double_counting(self) -> None:
        for key, name in [('api', 'API'), ('ops', 'Ops')]:
            self.store.save_project({'id': key, 'name': name}, 'human')
        project_milestone = self.store.save_milestone({'project_id': 'app', 'title': 'App only'}, 'human')
        initiative = self.store.save_milestone(
            {'title': 'Open-weight model factory', 'idempotency_key': 'factory'}, 'human'
        )
        self.assertIsNone(initiative['project_id'])
        self.assertEqual(initiative['scope'], 'workspace')
        self.assertEqual(initiative['id'], 'I-M1')
        self.assertEqual(initiative['project_ids'], [])
        self.assertEqual(
            self.store.save_milestone({'title': 'Open-weight model factory', 'idempotency_key': 'factory'}, 'human')[
                'id'
            ],
            initiative['id'],
        )
        self.assertEqual(self.store.save_milestone({'title': 'md to html workflows'}, 'human')['id'], 'I-M2')
        with self.assertRaises(Problem):
            self.store.save_milestone(
                {'project_id': 'app', 'title': 'Same key, other scope', 'idempotency_key': 'factory'}, 'human'
            )
        parent = self.store.create_task(
            {'project_id': 'app', 'title': 'App parent', 'status': 'ready', 'milestone_id': initiative['id']}, 'human'
        )
        child_done = self.store.create_task(
            {'project_id': 'app', 'title': 'Child one', 'status': 'ready', 'parent_id': parent['id']}, 'human'
        )
        self.store.create_task(
            {'project_id': 'app', 'title': 'Child two', 'status': 'ready', 'parent_id': parent['id']}, 'human'
        )
        api_task = self.store.create_task({'project_id': 'api', 'title': 'API work', 'status': 'ready'}, 'human')
        api_task = self.store.update_task(
            api_task['id'], {'version': api_task['version'], 'milestone_id': initiative['id']}, 'human', ''
        )
        self.store.update_task(
            child_done['id'], {'version': child_done['version'], 'status': 'done', 'result': 'shipped'}, 'human', ''
        )
        detail = self.store.milestone_detail(initiative['id'])
        self.assertEqual({t['project_id'] for t in detail['tasks']}, {'app', 'api'})
        self.assertEqual(detail['progress']['total_tickets'], 4)
        self.assertEqual(detail['progress']['work_items'], 4)
        self.assertEqual(detail['progress']['done'], 1)
        self.assertEqual(detail['progress']['percent'], 25)
        self.assertEqual(set(detail['project_ids']), {'app', 'api'})
        self.assertEqual(self.store.detail(api_task['id'])['effective_milestone_id'], initiative['id'])
        self._assert_milestone_listing(project_milestone['id'])
        with self.assertRaises(Problem):
            self.store.save_milestone({'version': detail['version'], 'project_id': 'app'}, 'human', initiative['id'])
        with self.assertRaises(Problem):
            self.store.save_milestone({'version': detail['version'], 'project_ids': ['app']}, 'human', initiative['id'])
        updated = self.store.save_milestone(
            {'version': detail['version'], 'status': 'active', 'project_ids': ['app', 'api', 'ops']},
            'human',
            initiative['id'],
        )
        self.assertIsNone(updated['project_id'])
        self.assertEqual(set(updated['project_ids']), {'app', 'api', 'ops'})
        self.assertEqual(updated['progress']['work_items'], 4)
        self.assertEqual(
            {t['id'] for t in self.store.listing({'milestone_id': initiative['id'], 'status': 'all'})},
            {t['id'] for t in detail['tasks']},
        )

    def test_existing_project_milestones_migrate_to_nullable_project(self) -> None:
        import sqlite3
        path = Path(self.directory.name) / 'legacy.db'
        legacy = Store(path)
        legacy.save_project({'id': 'app', 'name': 'App'}, 'human')
        kept = legacy.save_milestone({'project_id': 'app', 'title': 'Before initiatives'}, 'human')
        task = legacy.create_task(
            {'project_id': 'app', 'title': 'Kept work', 'status': 'ready', 'milestone_id': kept['id']}, 'human'
        )
        with sqlite3.connect(path) as db:
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('''CREATE TABLE milestones_legacy (
                id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),number INTEGER NOT NULL,
                title TEXT NOT NULL,description TEXT NOT NULL,outcome TEXT NOT NULL,status TEXT NOT NULL,
                target_date TEXT,version INTEGER NOT NULL,created_by TEXT NOT NULL,
                created_at REAL NOT NULL,updated_at REAL NOT NULL,idempotency_key TEXT UNIQUE,
                UNIQUE(project_id,number))''')
            db.execute('INSERT INTO milestones_legacy SELECT id,project_id,number,title,description,outcome,status,'
                       'target_date,version,created_by,created_at,updated_at,idempotency_key FROM milestones')
            db.execute('DROP TABLE milestones')
            db.execute('ALTER TABLE milestones_legacy RENAME TO milestones')
        with sqlite3.connect(path) as db:
            self.assertTrue(any(r[1] == 'project_id' and r[3] for r in db.execute('PRAGMA table_info(milestones)')))
        migrated = Store(path)
        with sqlite3.connect(path) as db:
            self.assertFalse(any(r[1] == 'project_id' and r[3] for r in db.execute('PRAGMA table_info(milestones)')))
        detail = migrated.milestone_detail(kept['id'])
        self.assertEqual(detail['project_id'], 'app')
        self.assertEqual(detail['scope'], 'project')
        self.assertEqual([t['id'] for t in detail['tasks']], [task['id']])
        self.assertEqual(migrated.save_milestone({'title': 'Initiative after migration'}, 'human')['id'], 'I-M1')
        self.assertEqual(migrated.save_milestone({'project_id': 'app', 'title': 'Next'}, 'human')['id'], 'APP-M2')

if __name__ == '__main__':
    unittest.main()
