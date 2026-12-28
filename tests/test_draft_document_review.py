import json
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store


class DraftDocumentReviewBench112(unittest.TestCase):
    def setUp(self) -> None:
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store=Store(Path(directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')
        self.store.create_task({'project_id':'app','title':'Do work','status':'ready'},'human')
        claim=self.store.claim({'project_id':'app'},'writer')
        self.task_id, self.token = claim['id'], claim['claim_token']

    def draft_memory(self) -> dict:
        lesson = {'task_id': self.task_id, 'kind': 'memory', 'title': 'Lesson', 'content': 'A durable fact.'}
        return self.store.save_document(lesson, 'writer', token=self.token)

    def move_to_review(self) -> dict:
        ask = {'version': self.store.detail(self.task_id)['version'], 'status': 'review', 'result': 'Done. Evidence.',
               'review_reason': 'decision', 'reason': 'Merge it?'}
        return self.store.update_task(self.task_id, ask, 'writer', self.token)

    def review(self, doc: dict, action: str, actor: str = 'human') -> dict:
        decision = {'version': doc['version'], 'revision': doc['revision'], 'action': action}
        token = self.token if actor == 'writer' else ''
        return self.store.review_document(doc['id'], decision, actor, token, human=actor == 'human')

    def approve_task(self, action: str = 'approve') -> dict:
        approval = {'version': self.store.detail(self.task_id)['version'], 'action': action, 'feedback': 'Ask first'}
        return self.store.review_task(self.task_id, approval, 'human', True)

    def test_review_and_publish_are_refused_while_a_document_is_still_a_draft(self) -> None:
        doc=self.draft_memory()
        with self.assertRaisesRegex(Problem, f"submit_document.*{doc['id']}|{doc['id']}.*submit_document"):
            self.move_to_review()
        with self.assertRaisesRegex(Problem, 'submit_document'):
            self.review(doc, 'publish', 'writer')
        self.assertEqual(self.store.detail(self.task_id)['status'],'in_progress')

    def test_review_queue_lists_drafts_and_the_human_can_submit_then_approve(self) -> None:
        first, stray = self.draft_memory(), self.draft_memory()
        submitted=self.review(first, 'submit', 'writer')
        self.assertEqual([draft['id'] for draft in self.store.review_queue()[0]['drafts']],[stray['id']])
        self.review(submitted,'approve')
        self.assertRaises(Problem, self.approve_task)
        self.review(self.review(stray,'submit'),'approve')
        self.assertEqual(self.approve_task()['status'],'done')

    def test_bench_391_drafts_added_after_the_question_neither_hold_nor_join_the_approval(self) -> None:
        def save(actor: str, key: str | None = None, **fields: object) -> dict:
            new = {} if key else {'task_id': self.task_id, 'title': 'Late', 'kind': 'proposal'}
            return self.store.save_document({'content': 'Later.', **new, **fields}, actor, key)
        shown = self.review(self.review(self.draft_memory(), 'submit', 'writer'), 'approve')
        self.approve_task('request_changes')
        self.token = self.store.claim({}, 'writer', self.task_id)['claim_token']
        self.move_to_review()
        self.token = ''
        late = {save('writer', shown['id'], version=shown['version'])['id'], save('writer')['id'], save('other')['id']}
        sent = self.review(save('writer'), 'submit', 'writer')
        self.assertRaises(Problem, self.approve_task)
        withdrawn = save('writer', sent['id'], version=sent['version'], content='Edited.')
        self.assertRaises(Problem, self.approve_task)
        self.review(self.review(withdrawn, 'submit'), 'approve')
        self.assertEqual({doc['id'] for doc in self.store.review_queue()[0]['other_drafts']}, late)
        self.assertEqual(self.approve_task()['status'], 'done')
        decided = json.loads(self.store.detail(self.task_id)['events'][-1]['body'])['drafts_not_covered']
        self.assertEqual({doc['document_id'] for doc in decided}, late)
