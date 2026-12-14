import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

# BENCH-145: a ticket waits in review only with a reason; these park it there for a decision.
DECIDE = {'review_reason': 'decision', 'reason': 'Merge it?'}


class ReviewQueueBlockers(unittest.TestCase):
    """BENCH-125: the review queue never offers an Approve that the server would refuse."""

    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def task_in_review(self, work_type: str = 'planned') -> dict:
        task = self.store.create_task(
            {'project_id': 'app', 'title': 'Parent ' + work_type, 'status': 'ready', 'work_type': work_type}, 'human'
        )
        claim=self.store.claim({},'agent',task['id'])
        return self.store.update_task(
            task['id'],
            {'version': claim['version'], 'status': 'review', **DECIDE, 'result': 'Done. Evidence attached.'},
            'agent',
            claim['claim_token'],
        )

    def add_child(self, parent: dict, work_type: str = 'planned', title: str = 'Child') -> dict:
        return self.store.create_task(
            {'project_id': 'app', 'title': title, 'status': 'ready', 'parent_id': parent['id'], 'work_type': work_type},
            'human',
        )

    def approve(self, task: dict) -> dict:
        current=self.store.detail(task['id'])
        return self.store.review_task(task['id'],{'version':current['version'],'action':'approve'},'human',True)

    def queue_task_ids(self) -> list[str]:
        queue = self.store.review_queue()
        self.assertEqual(self.store.review_count(), len(queue), 'BENCH-142: the batched count matches the queue')
        return [item['task']['id'] for item in queue if item['task'] and not item.get('task_blocked')]

    def test_task_with_open_subtickets_leaves_the_queue_and_is_listed_as_waiting_with_the_reason(self) -> None:
        parent=self.task_in_review()
        child=self.add_child(parent)
        self.assertNotIn(parent['id'],self.queue_task_ids())
        self.assertEqual(self.store.review_count(),0)
        waiting=self.store.review_waiting()
        self.assertEqual([entry['task']['id'] for entry in waiting],[parent['id']])
        self.assertIn(child['id'],waiting[0]['reason'])
        self.assertIn('subticket',waiting[0]['reason'])
        with self.assertRaises(Problem) as raised:
            self.approve(parent)
        self.assertIn(child['id'],str(raised.exception))

    def test_task_with_unfinished_dependency_waits_until_the_dependency_is_done(self) -> None:
        blocker=self.store.create_task({'project_id':'app','title':'Blocker','status':'ready'},'human')
        claim=self.store.claim({},'agent',blocker['id'])
        self.store.update_task(blocker['id'],{'version':claim['version'],'status':'done','result':'Done.'},'agent',claim['claim_token'])
        waiter=self.store.create_task({'project_id':'app','title':'Waiter','status':'ready','depends_on':[blocker['id']]},'human')
        claim=self.store.claim({},'agent',waiter['id'])
        parent = self.store.update_task(
            waiter['id'],
            {'version': claim['version'], 'status': 'review', **DECIDE, 'result': 'Done. Evidence attached.'},
            'agent',
            claim['claim_token'],
        )
        self.store.update_task(blocker['id'],{'version':self.store.detail(blocker['id'])['version'],'status':'ready'},'human','')
        self.assertNotIn(parent['id'],self.queue_task_ids())
        self.assertIn(blocker['id'],self.store.review_waiting()[0]['reason'])
        with self.assertRaises(Problem) as raised:
            self.approve(parent)
        self.assertIn(blocker['id'],str(raised.exception))
        claim=self.store.claim({},'agent',blocker['id'])
        self.store.update_task(blocker['id'],{'version':claim['version'],'status':'done','result':'Done.'},'agent',claim['claim_token'])
        self.assertIn(parent['id'],self.queue_task_ids())
        self.assertEqual(self.store.review_waiting(),[])

    def test_blocked_task_with_a_document_to_review_keeps_the_document_but_hides_the_task_decision(self) -> None:
        task=self.store.create_task({'project_id':'app','title':'Plan','status':'ready','work_type':'planned'},'human')
        claim=self.store.claim({},'agent',task['id'])
        token=claim['claim_token']
        doc = self.store.save_document(
            {'task_id': task['id'], 'kind': 'proposal', 'title': 'Plan', 'content': 'Do it.'}, 'agent', token=token
        )
        self.store.review_document(doc['id'],{'version':doc['version'],'revision':doc['revision'],'action':'submit'},'agent',token)
        parent=self.store.detail(task['id'])
        child=self.add_child(parent)
        item=next(entry for entry in self.store.review_queue() if entry['key']==parent['id'])
        self.assertEqual(len(item['documents']),1)
        self.assertIn(child['id'],item['task_blocked'])
        self.assertEqual(self.store.review_waiting(),[])
        self.assertEqual(self.store.review_count(),1)

    def test_proposal_and_research_parents_are_not_gated_by_implementation_children(self) -> None:
        for work_type in ('proposal','research'):
            with self.subTest(work_type=work_type):
                parent=self.task_in_review(work_type)
                self.add_child(parent,'planned')
                self.assertIn(parent['id'],self.queue_task_ids())
                self.assertEqual(self.approve(parent)['status'],'done')

    def test_planned_parent_is_still_gated_by_open_children_of_any_type(self) -> None:
        parent=self.task_in_review('planned')
        self.add_child(parent,'proposal')
        with self.assertRaises(Problem):
            self.approve(parent)

if __name__=='__main__':
    unittest.main()
