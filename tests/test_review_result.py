"""BENCH-116: a human review decision must not overwrite the agent's result."""
import json
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

# BENCH-145: a ticket waits in review only with a reason; these park it there for a decision.
DECIDE = {'review_reason': 'decision', 'reason': 'Merge it?'}

APPROVAL_TEXT = 'Approved by human review.'
EVIDENCE = 'Shipped in abc123; tests green.'


class ReviewKeepsResult(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'review.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def submit_for_review(self, result: str = EVIDENCE) -> dict:
        task = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')
        claim = self.store.claim({}, 'agent', task['id'])
        return self.store.update_task(
            task['id'],
            {'version': claim['version'], 'status': 'review', **DECIDE, 'result': result},
            'agent',
            claim['claim_token'],
        )

    def test_decisions_keep_result_and_record_note_in_event(self) -> None:
        for action, status in (('approve', 'done'), ('reject', 'cancelled')):
            with self.subTest(action=action):
                task = self.submit_for_review()
                decided = self.store.review_task(
                    task['id'], {'version': task['version'], 'action': action, 'feedback': 'looks fine'}, 'human', True
                )
                self.assertEqual(decided['status'], status)
                self.assertEqual(decided['result'], EVIDENCE)
                event = [e for e in self.store.detail(task['id'])['events'] if e['kind'] == 'review_decided'][-1]
                self.assertEqual(json.loads(event['body'])['feedback'], 'looks fine')

    def test_entering_review_requires_a_result(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')
        claim = self.store.claim({}, 'agent', task['id'])
        with self.assertRaises(Problem) as raised:
            self.store.update_task(
                task['id'], {'version': claim['version'], 'status': 'review'}, 'agent', claim['claim_token']
            )
        self.assertIn('result', raised.exception.message)

    def test_migration_restores_overwritten_results_once(self) -> None:
        restored_task = self.submit_for_review()
        untouched_task = self.submit_for_review('Plain evidence')
        self.store.review_task(
            restored_task['id'], {'version': restored_task['version'], 'action': 'approve'}, 'human', True
        )
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET result=? WHERE id=?', (APPROVAL_TEXT, restored_task['id']))
        with self.assertLogs('workbench.store', level='INFO') as logged:
            Store(self.path)
        self.assertIn(restored_task['id'], '\n'.join(logged.output))
        self.assertEqual(self.store.detail(restored_task['id'])['result'], EVIDENCE)
        self.assertEqual(self.store.detail(untouched_task['id'])['result'], 'Plain evidence')
        version = self.store.detail(restored_task['id'])['version']
        Store(self.path)
        self.assertEqual(self.store.detail(restored_task['id'])['version'], version)


if __name__ == '__main__':
    unittest.main()
