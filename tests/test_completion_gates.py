"""BENCH-74: only review-kind documents gate done; done needs a claim, the human UI or a retroactive reason."""
import tempfile
import unittest
from pathlib import Path
from workbench.store import Problem, Store


class CompletionGates(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'gates.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')

    def tearDown(self):
        self.directory.cleanup()

    def version(self):
        return self.store.detail(self.ticket['id'])['version']

    def complete(self, actor='agent', token='', **extra):
        return self.store.update_task(self.ticket['id'], {'version': self.version(), 'status': 'done', 'result': 'Shipped with evidence', **extra}, actor, token)

    def event_kinds(self):
        return [event['kind'] for event in self.store.detail(self.ticket['id'])['events']]

    def test_claimed_agent_can_complete(self):
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        self.assertEqual(self.complete(token=claim['claim_token'])['status'], 'done')

    def test_unclaimed_agent_cannot_complete(self):
        with self.assertRaises(Problem) as raised:
            self.complete()
        self.assertEqual(raised.exception.status, 409)
        self.assertIn('retroactive_reason', raised.exception.message)

    def test_retroactive_reason_allows_and_is_audited(self):
        done = self.complete(retroactive_reason='Work landed in commit abc before the ticket existed')
        self.assertEqual(done['status'], 'done')
        self.assertIn('completed_retroactively', self.event_kinds())

    def test_human_ui_can_complete_without_claim(self):
        self.assertEqual(self.complete(actor='human')['status'], 'done')

    def test_memory_document_does_not_block_done(self):
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        self.store.save_document({'task_id': self.ticket['id'], 'title': 'Lesson', 'content': 'note', 'kind': 'memory'}, 'agent', token=claim['claim_token'])
        self.store.save_document({'task_id': self.ticket['id'], 'title': 'Handoff', 'content': 'note'}, 'agent', token=claim['claim_token'])
        self.assertEqual(self.complete(token=claim['claim_token'])['status'], 'done')

    def test_proposal_document_still_blocks_done(self):
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        self.store.save_document({'task_id': self.ticket['id'], 'title': 'Plan', 'content': 'x', 'kind': 'proposal'}, 'agent', token=claim['claim_token'])
        with self.assertRaises(Problem) as raised:
            self.complete(token=claim['claim_token'])
        self.assertIn('Finish document reviews', raised.exception.message)


if __name__ == '__main__':
    unittest.main()
