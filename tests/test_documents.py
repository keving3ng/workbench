import sqlite3
import tempfile
import unittest
from pathlib import Path
from workbench.store import Problem, Store

class DocumentWorkflow(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.path=Path(self.directory.name)/'workbench.db'
        self.store=Store(self.path)
        self.store.save_project({'id':'app','name':'App'},'human')
        self.task=self.store.create_task({'project_id':'app','title':'Propose caching options','status':'ready','work_type':'proposal'},'human')

    def tearDown(self):self.directory.cleanup()

    def create(self,**kwargs):
        return self.store.save_document({'task_id':self.task['id'],'title':'Cache proposal','content':'# Recommendation\nUse local storage.',**kwargs},'writer')

    def decision(self,doc,action,**kwargs):
        return self.store.review_document(doc['id'],{'version':doc['version'],'revision':doc['revision'],'action':action,**kwargs},'human',human=True)

    def test_work_types_and_pickup_filter(self):
        planned=self.store.create_task({'project_id':'app','title':'Implement thing','status':'ready'},'human')
        self.assertEqual(planned['work_type'],'planned')
        self.assertEqual(self.store.listing({'work_type':'proposal'})[0]['id'],self.task['id'])
        self.assertEqual(self.store.claim({'project_id':'app','work_type':'planned'},'builder')['id'],planned['id'])
        with self.assertRaises(Problem):self.store.create_task({'project_id':'app','title':'Invalid','work_type':'other'},'human')

    def test_agent_submit_human_changes_and_revised_approval(self):
        claim=self.store.claim({'project_id':'app'},'writer')
        doc=self.store.save_document({'task_id':self.task['id'],'title':'Cache proposal','content':'First approach'},'writer',token=claim['claim_token'])
        submitted=self.store.review_document(doc['id'],{'version':doc['version'],'revision':1,'action':'submit'},'writer',claim['claim_token'])
        task=self.store.detail(self.task['id'])
        self.assertEqual(task['status'],'review')
        self.assertFalse(task['claim_active'])
        with self.assertRaises(Problem):self.store.claim({'project_id':'app'},'next-worker')
        with self.assertRaises(Problem):
            self.store.review_document(doc['id'],{'version':submitted['version'],'revision':1,'action':'approve'},'writer')
        changed=self.decision(submitted,'request_changes',feedback='Compare storage quotas and alternatives.')
        self.assertEqual(self.store.detail(self.task['id'])['status'],'ready')
        second=self.store.claim({'project_id':'app'},'writer-two')
        revised=self.store.save_document({'version':changed['version'],'title':doc['title'],'content':'## Alternatives\nCompared storage quotas.'},'writer-two',doc['id'],second['claim_token'])
        self.assertEqual(revised['revision'],2)
        self.assertEqual(revised['status'],'draft')
        submitted2=self.store.review_document(doc['id'],{'version':revised['version'],'revision':2,'action':'submit'},'writer-two',second['claim_token'])
        with self.assertRaises(Problem):self.decision(submitted,'approve')
        approved=self.decision(submitted2,'approve',feedback='Use this recommendation.')
        self.assertEqual(approved['status'],'approved')
        self.assertEqual([r['content'] for r in approved['revisions']],['## Alternatives\nCompared storage quotas.','First approach'])
        self.assertTrue(any(r['action']=='request_changes' and r['revision']==1 for r in approved['reviews']))
        task=self.store.detail(self.task['id'])
        self.assertEqual(task['status'],'review') # approval never silently starts implementation or completes work
        self.store.update_task(task['id'],{'version':task['version'],'status':'done','result':'Proposal approved; implementation is a separate task.'},'human','')

    def test_new_revision_invalidates_approval_and_done_requires_review(self):
        doc=self.create()
        with self.assertRaises(Problem):
            task=self.store.detail(self.task['id'])
            self.store.update_task(task['id'],{'version':task['version'],'status':'done','result':'Skipped review'},'human','')
        approved=self.decision(self.decision(doc,'submit'),'approve')
        revised=self.store.save_document({'version':approved['version'],'title':'Revised proposal','content':'Different recommendation'},'writer',doc['id'])
        self.assertEqual(revised['status'],'draft')
        self.assertEqual(self.store.detail(self.task['id'])['status'],'ready')
        self.assertEqual(revised['reviews'][-1]['revision'],1)
        with self.assertRaises(Problem):self.decision(approved,'approve')

    def test_feedback_required_and_claim_fences_document_writes(self):
        doc=self.create()
        submitted=self.decision(doc,'submit')
        with self.assertRaises(Problem):self.decision(submitted,'request_changes')
        with self.assertRaises(Problem):self.decision(submitted,'reject')
        changed=self.decision(submitted,'request_changes',feedback='Needs evidence')
        claim=self.store.claim({'project_id':'app'},'writer')
        with self.assertRaises(Problem):self.store.save_document({'version':changed['version'],'title':'Hijack','content':'Bad'},'other',doc['id'])
        with self.store.transaction() as db:db.execute('UPDATE tasks SET claim_until=0 WHERE id=?',(self.task['id'],))
        with self.assertRaises(Problem):self.store.save_document({'version':changed['version'],'title':'Late write','content':'Stale'},'writer',doc['id'],claim['claim_token'])

    def test_document_filters_and_backup(self):
        doc=self.create()
        self.decision(doc,'submit')
        listing=self.store.list_documents({'project_id':'app','work_type':'proposal','status':'in_review','q':'Cache'})
        self.assertEqual(listing[0]['id'],doc['id'])
        self.assertNotIn('content',listing[0])
        self.store.backup(Path(self.directory.name)/'backup.db')
        restored=Store(Path(self.directory.name)/'backup.db')
        self.assertEqual(restored.document_detail(doc['id'])['content'],doc['content'])

    def test_v1_database_migration_preserves_tasks_and_is_repeatable(self):
        # Recreate the original schema shape without the new column/tables.
        with sqlite3.connect(self.path) as db:
            db.executescript('DROP TABLE document_reviews; DROP TABLE document_revisions; DROP TABLE documents; ALTER TABLE tasks DROP COLUMN work_type; PRAGMA user_version=1;')
        migrated=Store(self.path)
        self.assertEqual(migrated.detail(self.task['id'])['work_type'],'planned')
        self.assertEqual(migrated.detail(self.task['id'])['title'],self.task['title'])
        reopened=Store(self.path)
        self.assertEqual(reopened.detail(self.task['id'])['documents'],[])
        with reopened.connect() as db:self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],4)

if __name__=='__main__':unittest.main()
