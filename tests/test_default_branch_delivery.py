"""BENCH-82: delivery receipts must name the default branch or explain why not."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store, is_default_branch

RECEIPT = {'commit_sha': 'abc123', 'branch': 'main', 'health_status': 'healthy'}


class DefaultBranchDelivery(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'delivery.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        task = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')
        self.claim = self.store.claim({}, 'worker', task['id'])

    def tearDown(self) -> None:
        self.directory.cleanup()

    def deliver(self, **changes) -> dict:
        return self.store.record_delivery(self.claim['id'], {**RECEIPT, **changes}, 'worker', self.claim['claim_token'])

    def test_default_branch_names_are_recognised(self) -> None:
        for branch in ('main', 'master', 'origin/main', 'refs/heads/main', 'refs/remotes/origin/master', ' main '):
            self.assertTrue(is_default_branch(branch), branch)
        for branch in ('task/BENCH-66', 'codex/bench-66', 'origin/codex/bench-66', 'mainline', ''):
            self.assertFalse(is_default_branch(branch), branch)

    def test_side_branch_delivery_is_rejected_with_remedy(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.deliver(branch='codex/bench-66')
        self.assertEqual(raised.exception.status, 400)
        self.assertIn('not the default branch', raised.exception.message)
        self.assertIn('non_default_branch_reason', raised.exception.message)

    def test_side_branch_delivery_with_reason_is_recorded(self) -> None:
        event = self.deliver(
            branch='task/SITE-10', non_default_branch_reason='Cloudflare preview deploy for review only'
        )
        self.assertFalse(event['metadata']['default_branch'])
        self.assertEqual(event['metadata']['non_default_branch_reason'], 'Cloudflare preview deploy for review only')

    def test_default_branch_delivery_is_marked(self) -> None:
        event = self.deliver(branch='origin/main')
        self.assertTrue(event['metadata']['default_branch'])
        self.assertIsNone(event['metadata']['non_default_branch_reason'])

    def test_unknown_receipt_field_is_named(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.deliver(image='sha256:x')
        self.assertIn('image', raised.exception.message)
        self.assertIn('Accepted:', raised.exception.message)


if __name__ == '__main__':
    unittest.main()
