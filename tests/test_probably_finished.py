"""BENCH-159: open, unclaimed tickets whose work looks finished are listed with the evidence; nothing is closed."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Store

RECEIPT = {'commit_sha': 'abc1234def', 'branch': 'main', 'release_id': 'rel-9', 'live_url': 'https://app.example',
           'health_status': 'healthy'}


class ProbablyFinished(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def task(self, title: str, **extra) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, 'status': 'ready', **extra}, 'human')

    def finish(self, task: dict, status: str = 'done') -> None:
        self.store.update_task(task['id'], {'version': task['version'], 'status': status, 'result': 'Shipped'},
                               'human', '', True)

    def listed(self) -> dict:
        return {item['id']: item for item in self.store.probably_finished({'project_id': 'app'})['items']}

    def delivered(self, health: str) -> dict:
        task = self.task('Delivered ' + health)
        self.store.record_delivery(task['id'], {**RECEIPT, 'health_status': health}, 'human', human=True)
        return task

    def documented(self, approve: bool) -> dict:
        task = self.task('Documented')
        doc = self.store.save_document({'task_id': task['id'], 'title': 'Plan', 'content': 'Do it'}, 'writer')
        doc = self.store.review_document(doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'submit'},
                                         'human', human=True)
        if approve:
            self.store.review_document(doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'approve'},
                                       'human', human=True)
        return task

    def parent(self, child_states: tuple) -> dict:
        task = self.task('Parent')
        for state in child_states:
            child = self.task('Child', parent_id=task['id'])
            if state != 'ready':
                self.finish(child, state)
        return task

    def test_bench_159_each_rule_lists_a_match_with_its_evidence_and_skips_a_near_miss(self) -> None:
        cases = {
            'healthy_delivery': (lambda: self.delivered('healthy'), lambda: self.delivered('unhealthy')),
            'document_approved': (lambda: self.documented(True), lambda: self.documented(False)),
            'subtasks_done': (lambda: self.parent(('done', 'cancelled')), lambda: self.parent(('done', 'ready'))),
        }
        for rule, (match, miss) in cases.items():
            with self.subTest(rule=rule):
                hit, other = match(), miss()
                listed = self.listed()
                self.assertNotIn(other['id'], listed)
                self.assertEqual(listed[hit['id']]['rules'], [rule])
                evidence = listed[hit['id']]['evidence'][0]
                self.assertEqual(evidence['rule'], rule)
                if rule == 'healthy_delivery':
                    self.assertEqual((evidence['live_url'], evidence['release_id']), ('https://app.example', 'rel-9'))
                elif rule == 'document_approved':
                    self.assertTrue(evidence['document_id'].startswith('DOC-'))
                else:
                    self.assertEqual(len(evidence['subtask_ids']), 2)
        # A parent whose subtasks were all cancelled has no finished work to show.
        self.assertNotIn(self.parent(('cancelled',))['id'], self.listed())

    def test_bench_159_claimed_and_cancelled_tickets_never_appear_and_the_check_changes_nothing(self) -> None:
        claimed, cancelled, kept = self.delivered('healthy'), self.delivered('healthy'), self.delivered('healthy')
        self.store.claim({}, 'worker', claimed['id'])
        cancelled = self.store.detail(cancelled['id'])
        self.store.update_task(cancelled['id'], {'version': cancelled['version'], 'status': 'cancelled',
                                                 'cancellation': {'resolution': 'duplicate', 'reason': 'Twice'}},
                               'human', '', True)
        before = {**self.store.export(), 'exported_at': None}
        self.assertEqual(list(self.listed()), [kept['id']])
        self.assertEqual({**self.store.export(), 'exported_at': None}, before)


if __name__ == '__main__':
    unittest.main()
