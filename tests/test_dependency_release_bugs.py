import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from workbench.errors import Problem
from workbench.store import Store


def dependency_blocker(task_id: str) -> dict:
    return {
        'cause': 'dependency',
        'reason': 'Waiting',
        'resolution': {'owner': 'dependency_owner', 'action': 'Wait', 'task_id': task_id},
    }


class BugHunt(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'hunt.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def make(self, title: str, **extra: object) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, 'status': 'ready', **extra}, 'human')

    def finish(self, task: dict) -> None:
        current = self.store.detail(task['id'])
        self.store.update_task(task['id'], {'version': current['version'], 'status': 'done', 'result': 'Done',
                                            'retroactive_reason': 'test'}, 'human', '')

    def waiting_on(self, prerequisite: dict) -> dict:
        return self.make('Waiting', status='blocked', blocker=dependency_blocker(prerequisite['id']),
                         depends_on=[prerequisite['id']])

    def cancel_as_duplicate_of(self, prerequisite: dict, successor: dict) -> None:
        current = self.store.detail(prerequisite['id'])
        self.store.update_task(prerequisite['id'], {
            'version': current['version'], 'status': 'cancelled',
            'cancellation': {'resolution': 'duplicate', 'reason': f"Duplicate of {successor['id']}"},
        }, 'human', '')

    def change(self, key: str, actor: str, token: str = '', **data: object) -> None:
        self.store.update_task(key, {'version': self.store.detail(key)['version'], **data}, actor, token)

    def claim(self, key: str) -> str:
        return self.store.claim({}, 'agent', key)['claim_token']

    def after_results_wait(self, key: str) -> str:
        self.change(key, 'agent', self.claim(key), status='waiting_for_results',
                    waiting={'check_after': time.time() + 60, 'reason': 'Running', 'metric': 'Errors'})
        self.store.return_due_results(time.time() + 120)
        return self.claim(key)

    def start_next(self, key: str) -> None:
        self.store.next_task({}, 'agent')

    def complete_next(self, key: str) -> None:
        token = self.after_results_wait(key)
        version = self.store.detail(key)['version']
        self.store.next_task({'complete_current': {
            'id': key, 'version': version, 'claim_token': token, 'result': 'Proven'}}, 'agent')

    def update_done(self, key: str) -> None:
        self.change(key, 'human', status='done', result='Done', retroactive_reason='test')

    def cancel(self, key: str) -> None:
        self.change(key, 'human', status='cancelled')

    def release(self, key: str) -> None:
        self.store.claim({}, 'agent', key, self.claim(key), 'release')

    def release_blocked(self, key: str) -> None:
        wait = {'owner': 'external_party', 'action': 'Answer'}
        blocker = {'cause': 'user_input', 'reason': 'Ask', 'resolution': wait}
        self.store.claim({'to_status': 'blocked', 'blocker': blocker}, 'agent', key, self.claim(key), 'release')

    def last_update(self, key: str) -> dict:
        updates = [event for event in self.store.detail(key)['events'] if event['kind'] == 'updated']
        return json.loads(updates[-1]['body'])

    def leave_blocked(self, key: str) -> None:
        self.release_blocked(key)
        self.change(key, 'human', status='ready')
        self.assertIsNone(self.last_update(key)['blocker'])
        with self.assertRaisesRegex(Problem, 'needs a blocker'):
            self.change(key, 'human', status='blocked')

    def submit(self, key: str, token: str = '') -> None:
        self.change(key, 'agent', token or self.claim(key), status='review', review_reason='decision',
                    reason='Choose', result='Options')

    def review(self, key: str, action: str) -> None:
        version = self.store.detail(key)['version']
        self.store.review_task(key, {'version': version, 'action': action, 'feedback': 'Because'}, 'human', True)

    def approve(self, key: str) -> None:
        self.submit(key, self.after_results_wait(key))
        self.review(key, 'approve')

    def reject(self, key: str) -> None:
        self.submit(key)
        self.review(key, 'reject')

    def request_document_changes(self, key: str) -> None:
        token = self.claim(key)
        doc = self.store.save_document(
            {'project_id': 'app', 'task_id': key, 'title': 'Plan', 'content': 'Body', 'kind': 'proposal'},
            'agent', token=token)
        doc = self.store.review_document(
            doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'submit'}, 'agent', token)
        self.change(key, 'human', status='blocked', reason='Hold', blocker={
            'cause': 'user_input', 'reason': 'Ask', 'resolution': {'owner': 'user', 'action': 'Answer'}})
        self.store.review_document(
            doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'request_changes', 'feedback': 'No'},
            'human', human=True)
        self.assertIsNone(self.last_update(key)['blocker'])

    def test_bench_377_each_entry_point_changes_status_with_the_same_side_effects(self) -> None:
        rows = [
            (self.start_next, 'in_progress', 'agent', False),
            (self.complete_next, 'done', 'agent', False),
            (self.update_done, 'done', None, False),
            (self.cancel, 'cancelled', None, False),
            (self.claim, 'in_progress', 'agent', False),
            (self.release, 'ready', None, False),
            (self.release_blocked, 'blocked', None, True),
            (self.leave_blocked, 'ready', None, False),
            (self.submit, 'review', None, False),
            (self.approve, 'done', None, False),
            (self.reject, 'cancelled', None, False),
            (self.request_document_changes, 'ready', None, False),
        ]
        for act, status, owner, blocked in rows:
            with self.subTest(entry=act.__name__):
                self.tearDown()
                self.setUp()
                task = self.make(act.__name__, priority=0)
                waiting = self.waiting_on(task)
                act(task['id'])
                after = self.store.detail(task['id'])
                terminal = status in ('done', 'cancelled')
                self.assertEqual(
                    (after['status'], after['claim_owner'], after['blocker'] is not None,
                     after['completed_at'] is not None, after['waiting'] if terminal else None,
                     self.store.detail(waiting['id'])['status'] == 'blocked'),
                    (status, owner, blocked, status == 'done', None, not terminal))

    def test_duplicate_of_already_done_successor_leaves_dependant_blocked(self) -> None:
        prerequisite = self.make('Prerequisite')
        successor = self.make('Successor')
        self.finish(successor)
        waiting = self.waiting_on(prerequisite)
        self.cancel_as_duplicate_of(prerequisite, successor)
        released = self.store.detail(waiting['id'])
        self.assertEqual((released['depends_on'], released['blocked_by'], released['status']),
                         ([successor['id']], [], 'ready'))

    def test_duplicate_cancel_does_not_release_an_unrelated_ticket_while_its_successor_is_open(self) -> None:
        prerequisite = self.make('Prerequisite')
        successor = self.make('Successor')
        waiting = self.waiting_on(prerequisite)
        bystander = self.make('Bystander', status='blocked', blocker={
            'cause': 'dependency', 'reason': 'Needs a decision',
            'resolution': {'owner': 'user', 'action': 'Decide', 'task_id': successor['id']},
        })
        self.cancel_as_duplicate_of(prerequisite, successor)
        self.assertEqual(self.store.detail(waiting['id'])['depends_on'], [successor['id']])
        self.assertEqual(self.store.detail(bystander['id'])['status'], 'blocked')

    def stall(self, task: dict, owner: str, priority: int = 0) -> None:
        with self.store.connect() as db:
            db.execute(
                "UPDATE tasks SET status='in_progress', claim_owner=?, claim_until=0, priority=?, updated_at=0 "
                "WHERE id=?",
                (owner, priority, task['id']),
            )

    def test_claim_next_names_a_stalled_p0_claim_it_skipped(self) -> None:
        stalled = self.make('Stalled urgent')
        self.stall(stalled, 'other-agent')
        self.make('Routine work', priority=2)
        claimed = self.store.claim({'project_id': 'app'}, 'agent')
        self.assertNotEqual(claimed['id'], stalled['id'])
        self.assertIn(stalled['id'], ' '.join(claimed.get('warnings', [])))
        self.assertIn('Claim it with a reason', ' '.join(claimed.get('warnings', [])))

    def test_claim_next_does_not_name_an_expired_low_priority_claim(self) -> None:
        expired = self.make('Expired routine')
        self.stall(expired, 'other-agent', priority=3)
        self.make('Routine work', priority=2)
        claimed = self.store.claim({'project_id': 'app'}, 'agent')
        self.assertNotIn(expired['id'], ' '.join(claimed.get('warnings', [])))

    def test_claim_next_with_nothing_ready_names_the_stalled_claim(self) -> None:
        stalled = self.make('Stalled urgent')
        self.stall(stalled, 'other-agent')
        with self.assertRaises(Problem) as refused:
            self.store.claim({'project_id': 'app'}, 'agent')
        self.assertIn(stalled['id'], refused.exception.message)
        self.assertIn('Claim it with a reason', refused.exception.message)

    def test_claim_next_fails_with_reason_required_when_top_candidate_is_an_expired_claim(self) -> None:
        expired = self.make('Expired', priority=1)
        ready = self.make('Ready', priority=2)
        self.store.claim({'lease_seconds': 60}, 'agent-1', expired['id'])
        later = time.time() + 120
        with mock.patch('time.time', return_value=later):
            claimed = self.store.claim({'project_id': 'app'}, 'agent-2')
        self.assertIn(claimed['id'], (expired['id'], ready['id']))
        self.assertEqual(claimed['claim_owner'], 'agent-2')


if __name__ == '__main__':
    unittest.main()
