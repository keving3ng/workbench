import json
import tempfile
import unittest
import uuid
from pathlib import Path

from workbench.store import Problem, Store


class DraftDocumentReviewBench112(unittest.TestCase):
    def setUp(self) -> None:
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store=Store(Path(directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')
        self.task_id=self.store.create_task({'project_id':'app','title':'Do work','status':'ready'},'human')['id']
        self.token=self.store.claim({},'writer',self.task_id)['claim_token']

    def draft_memory(self) -> dict:
        lesson = {'task_id': self.task_id, 'kind': 'memory', 'title': 'Lesson', 'content': 'A durable fact.'}
        return self.store.save_document(lesson, 'writer', token=self.token)

    def move_to_review(self, review_reason: str = 'decision', actor: str = 'writer') -> dict:
        ask = {'version': self.store.detail(self.task_id)['version'], 'status': 'review', 'result': 'Done. Evidence.',
               'review_reason': review_reason, 'reason': 'Merge it?'}
        return self.store.update_task(self.task_id, ask, actor, self.token if actor == 'writer' else '')

    def security_ticket(self) -> dict:
        ticket = {'project_id': 'app', 'title': 'Harden', 'status': 'ready', 'labels': ['security']}
        self.task_id = self.store.create_task(ticket, 'human')['id']
        return {'task_id': self.task_id, 'title': 'Notes', 'content': 'Spare.'}

    def review(self, doc: dict, action: str, actor: str = 'human') -> dict:
        decision = {'version': doc['version'], 'revision': doc['revision'], 'action': action, 'feedback': 'Later'}
        token = self.token if actor == 'writer' else ''
        return self.store.review_document(doc['id'], decision, actor, token, actor == 'human')

    def approve_task(self, action: str = 'approve') -> dict:
        approval = {'version': self.store.detail(self.task_id)['version'], 'action': action, 'feedback': 'Ask first'}
        return self.store.review_task(self.task_id, approval, 'human', True)

    def test_drafts_block_until_submitted_and_spare_ones_stay_listed_outside_approval(self) -> None:
        first, stray = self.draft_memory(), self.draft_memory()
        self.assertRaisesRegex(Problem, f"submit_document on .*{stray['id']}", self.move_to_review)
        self.assertRaisesRegex(Problem, 'submit_document', self.review, first, 'publish', 'writer')
        self.assertEqual(self.store.detail(self.task_id)['status'],'in_progress')
        self.review(self.review(first, 'submit', 'writer'), 'approve')
        self.assertEqual([draft['id'] for draft in self.store.review_queue()[0]['drafts']],[stray['id']])
        self.assertRaises(Problem, self.approve_task)
        self.review(self.review(stray,'submit'),'approve')
        self.assertEqual(self.approve_task()['status'],'done')
        spare=self.store.save_document(self.security_ticket(), 'other')['id']
        self.token=self.store.claim({},'writer',self.task_id)['claim_token']
        self.move_to_review('security_close')
        self.assertEqual([draft['id'] for draft in self.store.review_queue()[0]['other_drafts']],[spare])
        self.assertEqual(self.approve_task()['status'],'done')
        self.assertEqual(self.store.document_detail(spare)['status'],'draft')
        work=self.security_ticket()
        self.move_to_review('security_close', 'solo')
        self.store.save_document(work, 'solo')
        self.assertRaises(Problem, self.approve_task)

    def test_bench_383_a_proposal_review_leaves_out_only_revisions_begun_after_it_started(self) -> None:
        def save(actor: str, doc: dict | None = None) -> dict:
            new = {'task_id': self.task_id, 'title': 'Plan', 'kind': 'research'}
            target = {'version': self.store.document_detail(doc['id'])['version']} if doc else new
            token = self.token if actor == 'writer' else ''
            data = {'content': uuid.uuid4().hex, **target}
            return self.store.save_document(data, actor, doc and doc['id'], token)
        first, second = save('writer'), save('writer')
        self.review(self.review(first, 'submit', 'writer'), 'approve')
        self.approve_task('request_changes')
        self.token = self.store.claim({}, 'writer', self.task_id)['claim_token']
        save('writer', first)
        self.review(self.review(second, 'submit', 'writer'), 'approve')
        self.token = ''
        save('stranger', first)
        self.assertRaises(Problem, self.approve_task)
        self.review(self.review(self.store.document_detail(first['id']), 'submit'), 'approve')
        notes = save('stranger')
        routine = {'version': notes['version'], 'revision': 1, 'action': 'submit', 'routine': True}
        self.store.review_document(notes['id'], routine, 'stranger')
        save('writer', notes)
        save('writer', notes)
        self.assertEqual(self.approve_task()['status'], 'done')
        self.assertEqual(self.store.document_detail(notes['id'])['status'], 'draft')

    def test_bench_391_drafts_added_after_the_question_neither_hold_nor_join_the_approval(self) -> None:
        def save(actor: str, key: str | None = None, **fields: object) -> dict:
            new = {} if key else {'task_id': self.task_id, 'title': 'Late', 'kind': 'proposal'}
            return self.store.save_document({'content': 'Later.', **new, **fields}, actor, key)
        shown = self.review(self.review(self.draft_memory(), 'submit', 'writer'), 'reject')
        self.approve_task('request_changes')
        early = save('other')['id']
        self.token = self.store.claim({}, 'writer', self.task_id)['claim_token']
        self.move_to_review()
        self.token = ''
        sent = self.review(save('writer'), 'submit', 'writer')
        late = {early, save('writer', shown['id'], version=shown['version'])['id'], save('other')['id'], sent['id']}
        self.assertRaises(Problem, self.approve_task)
        edited = save('writer', sent['id'], version=sent['version'], title='Edited')
        self.assertRaises(Problem, self.approve_task)
        self.assertRaises(Problem, self.review, edited, 'approve')
        [submitted] = self.store.review_queue()[0]['documents']
        self.assertEqual((submitted['title'], submitted['revision'], submitted['newer_draft']), ('Late', 1, 2))
        self.assertEqual(self.review(submitted, 'approve')['reviews'][-1]['revision'], 1)
        self.assertEqual({doc['id'] for doc in self.store.review_queue()[0]['other_drafts']}, late)
        self.assertEqual(self.approve_task()['status'], 'done')
        decided = json.loads(self.store.detail(self.task_id)['events'][-1]['body'])['drafts_not_covered']
        self.assertEqual({doc['document_id'] for doc in decided}, late)
