"""BENCH-119: audit durations, recoveries and slate scoping must reflect what happened."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

LONG_AGO_SECONDS = 1000
SHORT_SECONDS = 60


class AuditAccuracy(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'accuracy.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.store.save_project({'id': 'other', 'name': 'Other'}, 'human')
        self.task = self.store.create_task({'project_id': 'app', 'title': 'Feature', 'status': 'ready'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def age_events(self, task_id: str) -> None:
        with self.store.transaction() as db:
            db.execute('UPDATE events SET created_at=created_at-? WHERE task_id=?', (LONG_AGO_SECONDS, task_id))

    def expire_lease(self, task_id: str) -> None:
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=? WHERE id=?', (1.0, task_id))

    def finish(self, claim: dict) -> None:
        self.store.update_task(
            claim['id'],
            {'version': claim['version'], 'status': 'done', 'result': 'ok'},
            claim['claim_owner'],
            claim['claim_token'],
        )

    def done_duration(self) -> float:
        return next(i for i in self.store.audit({})['items'] if i['kind'] == 'updated')['elapsed_seconds']

    def test_duration_starts_at_latest_resume_not_older_claim(self) -> None:
        """BENCH-119: a resumed claim restarts the clock for audit and turnaround stats."""
        first = self.store.claim({}, 'worker', self.task['id'])
        self.age_events(self.task['id'])
        self.expire_lease(self.task['id'])
        resumed = self.store.claim({}, 'worker', self.task['id'])
        self.assertEqual(resumed['status'], 'in_progress')
        self.finish(resumed)
        self.assertLess(self.done_duration(), SHORT_SECONDS)
        self.assertLess(self.store.stats({})['turnaround']['average_seconds'], SHORT_SECONDS)
        self.assertNotEqual(first['claim_token'], resumed['claim_token'])

    def test_duration_starts_at_transfer(self) -> None:
        """BENCH-119: a transferred claim restarts the clock for the new owner."""
        first = self.store.claim({}, 'worker-a', self.task['id'])
        self.age_events(self.task['id'])
        moved = self.store.claim(
            {'to_owner': 'worker-b', 'reason': 'handoff'}, 'worker-a', self.task['id'], first['claim_token'], 'transfer'
        )
        self.finish(moved)
        self.assertLess(self.done_duration(), SHORT_SECONDS)

    def test_next_task_records_recovery_with_previous_owner(self) -> None:
        """BENCH-119: next_task takeover of an expired claim logs claim_recovered, not a plain claim."""
        self.store.claim({}, 'worker-a', self.task['id'])
        self.expire_lease(self.task['id'])
        taken = self.store.next_task({'project_id': 'app'}, 'worker-b')
        self.assertEqual(taken['next_task']['id'], self.task['id'])
        recovered = [i for i in self.store.audit({})['items'] if i['kind'] == 'claim_recovered']
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]['metadata']['old_owner'], 'worker-a')
        self.assertEqual(recovered[0]['metadata']['new_owner'], 'worker-b')
        self.assertTrue(recovered[0]['metadata']['reason'])

    def test_slate_project_comes_from_tasks_and_rejects_mismatch(self) -> None:
        """BENCH-119: slate project is derived from its tasks; cross-project and bool input are rejected."""
        elsewhere = self.store.create_task({'project_id': 'other', 'title': 'Elsewhere'}, 'human')
        slate = self.store.record_slate({'task_ids': [self.task['id']], 'total_complexity': 2}, 'worker')
        self.assertEqual(slate['project_id'], 'app')
        self.assertEqual(
            [i['kind'] for i in self.store.audit({'project_id': 'app', 'event_type': 'slate'})['items']], ['slate']
        )
        cases = [
            {'task_ids': [self.task['id'], elsewhere['id']], 'total_complexity': 2},
            {'task_ids': [self.task['id']], 'total_complexity': 2, 'project_id': 'other'},
            {'task_ids': [self.task['id']], 'total_complexity': True},
        ]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(Problem):
                self.store.record_slate(payload, 'worker')


if __name__ == '__main__':
    unittest.main()
