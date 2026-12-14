"""BENCH-76: compact list/heartbeat payloads and no task version bump from document writes."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.store import TASK_LIST_FIELDS, TASK_SUMMARY_FIELDS, Problem, Store, task_summary


class CompactResponses(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'compact.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task(
            {'project_id': 'app', 'title': 'Ship', 'status': 'ready', 'description': 'x' * 5000}, 'human'
        )

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_compact_listing_omits_descriptions(self) -> None:
        items = self.store.listing({'project_id': 'app', 'compact': 'true'})
        self.assertEqual(set(items[0]), set(TASK_SUMMARY_FIELDS))
        self.assertNotIn('description', items[0])
        full = self.store.listing({'project_id': 'app'})
        self.assertEqual(full[0]['description'], 'x' * 5000)

    def test_compact_and_list_views_match_the_full_listing(self) -> None:
        """BENCH-142: compact and view=list rows are built in batched queries but must agree with the full rows."""
        part = self.store.create_task(
            {'project_id': 'app', 'title': 'Part', 'status': 'ready', 'parent_id': self.ticket['id']}, 'human'
        )
        child = self.store.create_task(
            {'project_id': 'app', 'title': 'Later', 'status': 'blocked',
             'depends_on': [part['id']], 'blocker': {'cause': 'dependency', 'reason': 'waits', 'resolution': {
                 'owner': 'user', 'action': 'wait', 'user_action': 'Pick one\nlong notes',
                 'task_id': self.ticket['id']}}},
            'human',
        )
        receipt = {'commit_sha': 'abc123', 'branch': 'main', 'health_status': 'healthy', 'summary': 'y' * 4000}
        self.store.record_delivery(part['id'], receipt, 'human', human=True)
        full = self.store.listing({'project_id': 'app'})
        compact = self.store.listing({'project_id': 'app', 'compact': 'true'})
        self.assertEqual(compact, [task_summary(t) for t in full])
        self.assertEqual({t['id'] for t in compact}, {self.ticket['id'], part['id'], child['id']})
        rows = {t['id']: t for t in self.store.listing({'project_id': 'app', 'view': 'list'})}
        trimmed = {'blocker', 'subtask_progress', 'delivery_receipt', 'prerequisites'}
        for task in full:
            with self.subTest(task=task['id']):
                row = rows[task['id']]
                self.assertEqual(tuple(row), TASK_LIST_FIELDS)
                self.assertEqual({k: v for k, v in row.items() if k not in trimmed},
                                 {k: task[k] for k in TASK_LIST_FIELDS if k not in trimmed})
        self.assertEqual(rows[self.ticket['id']]['subtask_progress'], {'done': 0, 'work_items': 1})
        self.assertIsNone(rows[part['id']]['subtask_progress'])
        self.assertEqual(rows[child['id']]['blocker'], {'cause': 'dependency', 'resolution': {
            'owner': 'user', 'task_id': self.ticket['id'], 'user_action': 'Pick one'}})
        # BENCH-149: the blocked page names each linked ticket (depends_on and resolution.task_id) with its status.
        self.assertEqual(rows[child['id']]['prerequisites'], [{'id': part['id'], 'title': 'Part', 'status': 'ready'},
                                                              {'id': self.ticket['id'], 'title': 'Ship',
                                                               'status': 'ready'}])
        self.assertEqual(rows[part['id']]['prerequisites'], [])
        self.assertEqual(rows[part['id']]['delivery_receipt'], {'commit_sha': 'abc123', 'branch': 'main',
                                                                'release_id': None, 'health_status': 'healthy',
                                                                'live_url': None})
        with self.assertRaises(Problem):
            self.store.listing({'project_id': 'app', 'view': 'everything'})

    def test_heartbeat_returns_lease_receipt_only(self) -> None:
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        renewed = self.store.claim({}, 'agent', self.ticket['id'], claim['claim_token'], 'heartbeat')
        self.assertEqual(
            set(renewed), {'id', 'version', 'status', 'claim_owner', 'claim_until', 'lease_expires_at', 'claim_token'}
        )
        self.assertEqual(renewed['claim_token'], claim['claim_token'])

    def test_task_document_save_keeps_task_version(self) -> None:
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        before = self.store.detail(self.ticket['id'])['version']
        self.store.save_document(
            {'task_id': self.ticket['id'], 'title': 'Notes', 'content': 'hello'}, 'agent', token=claim['claim_token']
        )
        self.assertEqual(self.store.detail(self.ticket['id'])['version'], before)
        updated = self.store.update_task(
            self.ticket['id'], {'version': before, 'title': 'Ship it'}, 'agent', claim['claim_token']
        )
        self.assertEqual(updated['title'], 'Ship it')

    def test_mcp_tasks_default_compact_and_opt_out(self) -> None:
        with patch('workbench.mcp.request', return_value={}) as request:
            mcp.call('tasks', {'project_id': 'app'})
            request.assert_called_with('GET', '/api/tasks?project_id=app&compact=true')
            mcp.call('tasks', {'project_id': 'app', 'compact': False})
            request.assert_called_with('GET', '/api/tasks?project_id=app&compact=false')


if __name__ == '__main__':
    unittest.main()
