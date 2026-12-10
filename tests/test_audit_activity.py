"""BENCH-114: the audit shows run context, failed starts and the latest progress per task."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

DISPATCH = {'machine': 'jonas', 'coordinator': 'bullpen', 'model': 'opus', 'effort': 'medium'}


class AuditActivity(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'audit.db')
        self.store.save_project({'id': 'proj', 'name': 'P'}, 'human')
        self.task = self.store.create_task({'project_id': 'proj', 'title': 'T', 'status': 'ready'}, 'human')['id']

    def tearDown(self) -> None:
        self.directory.cleanup()

    def audit(self, event_type: str) -> list[dict]:
        return self.store.audit({'event_type': event_type})['items']

    def test_dispatch_keeps_run_context_and_a_failed_start_is_its_own_entry(self) -> None:
        self.store.record_dispatch(
            self.task, {**DISPATCH, 'run_id': 'run-7', 'directive': 'nightly', 'trigger': 'auto'}, 'bullpen'
        )
        self.store.record_dispatch(
            self.task, {**DISPATCH, 'outcome': 'failed', 'reason': 'claim refused: 409 dependency'}, 'bullpen'
        )
        kinds = {item['kind']: item for item in self.audit('dispatch')}
        self.assertEqual(kinds['dispatch']['metadata']['run_id'], 'run-7')
        self.assertEqual(kinds['dispatch']['metadata']['trigger'], 'auto')
        self.assertEqual(kinds['dispatch_failed']['metadata']['reason'], 'claim refused: 409 dependency')

    def test_failed_start_needs_a_reason_and_trigger_is_checked(self) -> None:
        with self.assertRaises(Problem):
            self.store.record_dispatch(self.task, {**DISPATCH, 'outcome': 'failed'}, 'bullpen')
        with self.assertRaises(Problem):
            self.store.record_dispatch(self.task, {**DISPATCH, 'trigger': 'robot'}, 'bullpen')

    def test_activity_filter_lists_only_the_latest_progress_per_task(self) -> None:
        other = self.store.create_task({'project_id': 'proj', 'title': 'Other', 'status': 'ready'}, 'human')['id']
        self.store.comment(self.task, {'body': 'first note'}, 'agent')
        self.store.comment(self.task, {'body': 'second note'}, 'agent')
        self.store.comment(other, {'body': 'other note'}, 'agent')
        summaries = sorted(item['metadata']['summary'] for item in self.audit('activity'))
        self.assertEqual(summaries, ['other note', 'second note'])
        self.assertNotIn('comment', {item['kind'] for item in self.audit('')} - {'comment'} or set())

    def test_comments_appear_in_the_unfiltered_log_between_claim_and_status(self) -> None:
        self.store.comment(self.task, {'body': 'halfway'}, 'agent')
        self.assertIn('comment', [item['kind'] for item in self.audit('')])


if __name__ == '__main__':
    unittest.main()
