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
        self.store = Store(Path(self.directory.name) / 'hunt.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def make(self, title: str, **extra: object) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, 'status': 'ready', **extra}, 'human')

    def finish(self, task: dict) -> None:
        current = self.store.detail(task['id'])
        self.store.update_task(
            task['id'],
            {'version': current['version'], 'status': 'done', 'result': 'Done', 'retroactive_reason': 'test'},
            'human',
            '',
        )

    def test_next_task_complete_current_leaves_dependants_blocked(self) -> None:
        first = self.make('First', priority=1)
        waiting = self.make('Waiting', status='blocked', blocker=dependency_blocker(first['id']),
                            depends_on=[first['id']])
        claimed = self.store.claim({}, 'agent', first['id'])
        self.store.next_task({'complete_current': {
            'id': first['id'], 'version': claimed['version'], 'claim_token': claimed['claim_token'],
            'result': 'Finished with evidence',
        }}, 'agent')
        self.assertEqual(self.store.detail(first['id'])['status'], 'done')
        self.assertNotEqual(self.store.detail(waiting['id'])['status'], 'blocked')

    def test_duplicate_of_already_done_successor_leaves_dependant_blocked(self) -> None:
        prerequisite = self.make('Prerequisite')
        successor = self.make('Successor')
        self.finish(successor)
        waiting = self.make('Waiting', status='blocked', blocker=dependency_blocker(prerequisite['id']),
                            depends_on=[prerequisite['id']])
        current = self.store.detail(prerequisite['id'])
        self.store.update_task(prerequisite['id'], {
            'version': current['version'], 'status': 'cancelled',
            'cancellation': {'resolution': 'duplicate', 'reason': f"Duplicate of {successor['id']}"},
        }, 'human', '')
        released = self.store.detail(waiting['id'])
        self.assertEqual(released['depends_on'], [successor['id']])
        self.assertEqual(released['blocked_by'], [])
        self.assertEqual(released['status'], 'ready')

    def test_duplicate_cancel_does_not_release_an_unrelated_ticket_while_its_successor_is_open(self) -> None:
        prerequisite = self.make('Prerequisite')
        successor = self.make('Successor')
        waiting = self.make('Waiting', status='blocked', blocker=dependency_blocker(prerequisite['id']),
                            depends_on=[prerequisite['id']])
        bystander = self.make('Bystander', status='blocked', blocker={
            'cause': 'dependency', 'reason': 'Needs a decision',
            'resolution': {'owner': 'user', 'action': 'Decide', 'task_id': successor['id']},
        })
        current = self.store.detail(prerequisite['id'])
        self.store.update_task(prerequisite['id'], {
            'version': current['version'], 'status': 'cancelled',
            'cancellation': {'resolution': 'duplicate', 'reason': f"Duplicate of {successor['id']}"},
        }, 'human', '')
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
