import tempfile
import unittest
from pathlib import Path
from workbench.store import Problem,Store

class Milestones(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'db.sqlite')
        for key,name in [('app','App'),('api','API'),('ops','Ops')]:
            self.store.save_project({'id':key,'name':name},'human')
    def tearDown(self):self.temp.cleanup()
    def task(self,project,milestone=None):
        return self.store.create_task({'project_id':project,'title':'Work','status':'ready','milestone_id':milestone},'human')
    def test_cross_project_scope_filters_and_counts_once(self):
        milestone=self.store.save_milestone({'project_id':'app','project_ids':['api'],'title':'Shared outcome'},'human')
        self.assertEqual(set(milestone['project_ids']),{'app','api'})
        self.assertEqual({p['id'] for p in milestone['projects']},{'app','api'})
        first=self.task('app',milestone['id']);second=self.task('api',milestone['id'])
        self.assertEqual({m['id'] for m in self.store.milestones({'project_id':'api'})},{milestone['id']})
        detail=self.store.milestone_detail(milestone['id'])
        self.assertEqual({t['id'] for t in detail['tasks']},{first['id'],second['id']})
        self.assertEqual(detail['progress']['total_tickets'],2)
        self.assertEqual(detail['progress']['work_items'],2)
    def test_ticket_assignment_requires_project_in_scope(self):
        milestone=self.store.save_milestone({'project_id':'app','project_ids':['api'],'title':'Shared outcome'},'human')
        with self.assertRaises(Problem):self.task('ops',milestone['id'])
    def test_cannot_remove_project_with_assigned_ticket(self):
        milestone=self.store.save_milestone({'project_id':'app','project_ids':['api'],'title':'Shared outcome'},'human')
        self.task('api',milestone['id'])
        with self.assertRaises(Problem):self.store.save_milestone({'version':milestone['version'],'project_ids':[]},'human',milestone['id'])
    def test_existing_single_project_milestone_keeps_scope(self):
        milestone=self.store.save_milestone({'project_id':'app','title':'Local outcome'},'human')
        self.assertEqual(milestone['project_ids'],['app'])
        self.assertEqual([m['id'] for m in self.store.milestones({'project_id':'app'})],[milestone['id']])

if __name__=='__main__':unittest.main()
