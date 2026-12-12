import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

# BENCH-145: a ticket waits in review only with a reason; these park it there for a decision.
DECIDE = {'review_reason': 'decision', 'reason': 'Merge it?'}


class DraftDocumentReview(unittest.TestCase):
    """BENCH-112: a draft attached document can never strand a task in review."""

    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')
        self.store.create_task({'project_id':'app','title':'Do work','status':'ready'},'human')
        self.claim=self.store.claim({'project_id':'app'},'writer')
        self.task_id=self.claim['id']
        self.token=self.claim['claim_token']

    def tearDown(self) -> None:
        self.directory.cleanup()

    def draft_memory(self) -> dict:
        return self.store.save_document(
            {'task_id': self.task_id, 'kind': 'memory', 'title': 'Lesson', 'content': 'A durable fact.'},
            'writer',
            token=self.token,
        )

    def move_to_review(self) -> dict:
        task=self.store.detail(self.task_id)
        return self.store.update_task(
            self.task_id,
            {'version': task['version'], 'status': 'review', **DECIDE, 'result': 'Done. Evidence attached.'},
            'writer',
            self.token,
        )

    def human_review(self, doc: dict, action: str) -> dict:
        return self.store.review_document(
            doc['id'], {'version': doc['version'], 'revision': doc['revision'], 'action': action}, 'human', human=True
        )

    def test_review_is_refused_while_a_document_is_still_a_draft(self) -> None:
        doc=self.draft_memory()
        with self.assertRaises(Problem) as raised:
            self.move_to_review()
        self.assertIn(doc['id'],str(raised.exception))
        self.assertIn('submit_document',str(raised.exception))
        self.assertEqual(self.store.detail(self.task_id)['status'],'in_progress')

    def test_review_queue_lists_drafts_and_the_human_can_submit_then_approve(self) -> None:
        first=self.draft_memory()
        stray = self.store.save_document(
            {'task_id': self.task_id, 'kind': 'memory', 'title': 'Stray', 'content': 'Never submitted.'},
            'writer',
            token=self.token,
        )
        submitted=self.store.review_document(first['id'],{'version':first['version'],'revision':first['revision'],'action':'submit'},'writer',self.token)
        item=next(entry for entry in self.store.review_queue() if entry['task'] and entry['task']['id']==self.task_id)
        self.assertEqual([draft['id'] for draft in item['drafts']],[stray['id']])
        self.human_review(submitted,'approve')
        task=self.store.detail(self.task_id)
        with self.assertRaises(Problem):
            self.store.review_task(self.task_id,{'version':task['version'],'action':'approve'},'human',True)
        pending=self.human_review(stray,'submit')
        self.human_review(pending,'approve')
        task=self.store.detail(self.task_id)
        self.assertEqual(self.store.review_task(self.task_id,{'version':task['version'],'action':'approve'},'human',True)['status'],'done')

    def test_publish_refusal_tells_the_agent_how_to_get_a_memory_approved(self) -> None:
        doc=self.draft_memory()
        with self.assertRaises(Problem) as raised:
            self.store.review_document(doc['id'],{'version':doc['version'],'revision':doc['revision'],'action':'publish'},'writer',self.token)
        self.assertIn('submit_document',str(raised.exception))
