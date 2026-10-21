import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from workbench.store import Problem, Store

class Coordination(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App','locations':{'mac':'/code/app'}},'human')

    def tearDown(self):
        self.directory.cleanup()

    def task(self,**values):
        return self.store.create_task({'project_id':'app','title':'Ship a feature','status':'ready',**values},'human')

    def test_atomic_pickup(self):
        ticket=self.task()
        def attempt(index):
            try: return self.store.claim({'project_id':'app'},f'agent-{index}')
            except Problem as error: return error.status
        with ThreadPoolExecutor(max_workers=12) as pool:
            results=list(pool.map(attempt,range(12)))
        winners=[result for result in results if isinstance(result,dict)]
        self.assertEqual(len(winners),1)
        self.assertEqual(winners[0]['id'],ticket['id'])
        self.assertEqual(winners[0]['project']['locations']['mac'],'/code/app')
        self.assertNotIn('claim_token',self.store.detail(ticket['id']))
        self.assertNotIn(winners[0]['claim_token'],json.dumps(self.store.events(0)))

    def test_expired_worker_cannot_finish_and_reclaim_fences_old_token(self):
        ticket=self.task()
        first=self.store.claim({},'first',ticket['id'])
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=0 WHERE id=?',(ticket['id'],))
        with self.assertRaises(Problem):
            self.store.update_task(ticket['id'],{'version':first['version'],'status':'done','result':'Finished'},'first',first['claim_token'])
        second=self.store.claim({'project_id':'app'},'second')
        with self.assertRaises(Problem):
            self.store.update_task(ticket['id'],{'version':second['version'],'status':'done','result':'Late finish'},'first',first['claim_token'])
        completed=self.store.update_task(ticket['id'],{'version':second['version'],'status':'done','result':'Implemented; reviewed diff'},'second',second['claim_token'])
        self.assertEqual(completed['status'],'done')
        self.assertFalse(completed['claim_active'])

    def test_dependency_blocks_pickup_and_prevents_cycles(self):
        first=self.task(status='backlog')
        second=self.task(depends_on=[first['id']])
        with self.assertRaises(Problem): self.store.claim({'project_id':'app'},'agent')
        with self.assertRaises(Problem):
            self.store.update_task(first['id'],{'version':1,'depends_on':[second['id']]},'human','')
        self.store.update_task(first['id'],{'version':1,'status':'done','result':'Prerequisite complete'},'human','')
        self.assertEqual(self.store.claim({'project_id':'app'},'agent')['id'],second['id'])

    def test_optimistic_edits_and_idempotent_capture(self):
        first=self.task(idempotency_key='request-a')
        again=self.task(idempotency_key='request-a')
        self.assertEqual(first['id'],again['id'])
        self.store.update_task(first['id'],{'version':1,'title':'New title'},'human','')
        with self.assertRaises(Problem): self.store.update_task(first['id'],{'version':1,'title':'Stale title'},'human','')
        self.assertEqual(self.store.detail(first['id'])['title'],'New title')

    def test_heartbeat_release_and_comment_threads(self):
        ticket=self.task()
        claim=self.store.claim({},'agent',ticket['id'])
        renewed=self.store.claim({'lease_seconds':3600},'agent',ticket['id'],claim['claim_token'],'heartbeat')
        self.assertGreater(renewed['version'],claim['version'])
        self.assertGreater(renewed['claim_until'],claim['claim_until'])
        comment=self.store.comment(ticket['id'],{'body':'Need another agent to review the interface.'},'agent')
        self.store.comment(ticket['id'],{'body':'Reviewed.','reply_to':comment['id']},'reviewer')
        other=self.task()
        with self.assertRaises(Problem): self.store.comment(other['id'],{'body':'Wrong ticket','reply_to':comment['id']},'reviewer')
        released=self.store.claim({'reason':'Handing off'},'agent',ticket['id'],claim['claim_token'],'release')
        self.assertEqual(released['status'],'ready')
        self.assertFalse(released['claim_active'])

    def test_human_can_requeue_expired_work_without_old_claim_token(self):
        ticket=self.task()
        claim=self.store.claim({},'agent',ticket['id'])
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=0 WHERE id=?',(ticket['id'],))
        requeued=self.store.update_task(ticket['id'],{'version':claim['version'],'status':'ready'},'human','')
        self.assertEqual(requeued['status'],'ready')
        self.assertIsNone(requeued['claim_owner'])

    def test_infrastructure_request_can_block_an_application_ticket(self):
        self.store.save_project({'id':'infra','name':'Keg'},'human')
        infra=self.store.create_task({'project_id':'infra','title':'Onboard application requirements','status':'ready','labels':['infrastructure']},'human')
        app=self.task(depends_on=[infra['id']])
        with self.assertRaises(Problem):self.store.claim({'project_id':'app'},'app-agent')
        claim=self.store.claim({'project_id':'infra'},'keg-agent')
        self.store.comment(infra['id'],{'body':'Integration contract is ready.'},'keg-agent')
        self.store.update_task(infra['id'],{'version':claim['version'],'status':'done','result':'Keg change complete; release reference recorded.'},'keg-agent',claim['claim_token'])
        self.assertEqual(self.store.claim({'project_id':'app'},'app-agent')['id'],app['id'])

    def test_done_requires_evidence_and_backup_is_restorable(self):
        ticket=self.task()
        with self.assertRaises(Problem): self.store.update_task(ticket['id'],{'version':1,'status':'done'},'human','')
        self.store.backup(Path(self.directory.name)/'backup.db')
        restored=Store(Path(self.directory.name)/'backup.db')
        self.assertEqual(restored.detail(ticket['id'])['title'],ticket['title'])

if __name__=='__main__':unittest.main()
