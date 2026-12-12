"""BENCH-74: only review-kind documents gate done; done needs a claim, the human UI or a retroactive reason."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

# BENCH-145: a ticket waits in review only with a reason; these tests park it there for a decision.
DECISION = {'review': {'review_reason': 'decision', 'reason': 'Ship it?'}}


class CompletionGates(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'gates.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def version(self) -> int:
        return self.store.detail(self.ticket['id'])['version']

    def complete(self, actor: str = 'agent', token: str = '', **extra) -> dict:
        return self.store.update_task(
            self.ticket['id'],
            {'version': self.version(), 'status': 'done', 'result': 'Shipped with evidence', **extra},
            actor,
            token,
        )

    def event_kinds(self) -> list[str]:
        return [event['kind'] for event in self.store.detail(self.ticket['id'])['events']]

    def test_unclaimed_agent_cannot_complete(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.complete()
        self.assertEqual(raised.exception.status, 409)
        self.assertIn('retroactive_reason', raised.exception.message)

    def test_retroactive_reason_allows_and_is_audited(self) -> None:
        done = self.complete(retroactive_reason='Work landed in commit abc before the ticket existed')
        self.assertEqual(done['status'], 'done')
        self.assertIn('completed_retroactively', self.event_kinds())

    def test_memory_document_does_not_block_done(self) -> None:
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        self.store.save_document(
            {'task_id': self.ticket['id'], 'title': 'Lesson', 'content': 'note', 'kind': 'memory'},
            'agent',
            token=claim['claim_token'],
        )
        self.store.save_document(
            {'task_id': self.ticket['id'], 'title': 'Handoff', 'content': 'note'}, 'agent', token=claim['claim_token']
        )
        self.assertEqual(self.complete(token=claim['claim_token'])['status'], 'done')

    def test_proposal_document_still_blocks_done(self) -> None:
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        self.store.save_document(
            {'task_id': self.ticket['id'], 'title': 'Plan', 'content': 'x', 'kind': 'proposal'},
            'agent',
            token=claim['claim_token'],
        )
        with self.assertRaises(Problem) as raised:
            self.complete(token=claim['claim_token'])
        self.assertIn('Finish document reviews', raised.exception.message)

    def test_bench_129_result_text_with_done_in_one_update_or_error_names_the_sequence(self) -> None:
        claim = self.store.claim({}, 'agent', self.ticket['id'])
        bad_results = (
            ({'result': {'summary': 'x'}}, 'result must be text'),
            ({'result': '  '}, 'requires a non-empty text result'),
        )
        for bad, expected in bad_results:
            with self.subTest(bad=bad), self.assertRaises(Problem) as raised:
                self.complete(token=claim['claim_token'], **bad)
            self.assertIn('same update that sets status=done', raised.exception.message)
            self.assertIn(expected, raised.exception.message)
        self.assertEqual(self.complete(token=claim['claim_token'])['status'], 'done')

    def test_bench_128_child_finishes_after_its_parent_is_done(self) -> None:
        """BULLPEN-135 got 409 'Reopen the parent hierarchy' moving to review/done because BULLPEN-67 was done."""
        parent = self.store.create_task({'project_id': 'app', 'title': 'Survey', 'work_type': 'research'}, 'human')
        review_child = self.store.create_task(
            {'project_id': 'app', 'title': 'Follow-up A', 'parent_id': parent['id']}, 'human')
        done_child = self.store.create_task(
            {'project_id': 'app', 'title': 'Follow-up B', 'parent_id': parent['id']}, 'human')
        claims = {child['id']: self.store.claim({}, 'agent', child['id']) for child in (review_child, done_child)}
        parent_version = self.store.detail(parent['id'])['version']
        self.store.update_task(
            parent['id'], {'version': parent_version, 'status': 'done', 'result': 'Surveyed'}, 'human', '')
        for child, status in ((review_child, 'review'), (done_child, 'done')):
            child_version = self.store.detail(child['id'])['version']
            moved = self.store.update_task(
                child['id'],
                {'version': child_version, 'status': status, 'result': 'Shipped', **DECISION.get(status, {})},
                'agent',
                claims[child['id']]['claim_token'],
            )
            self.assertEqual(moved['status'], status)
        self.assertEqual(self.store.detail(parent['id'])['status'], 'done')
        with self.assertRaises(Problem) as raised:
            reopen_version = self.store.detail(done_child['id'])['version']
            self.store.update_task(done_child['id'], {'version': reopen_version, 'status': 'ready'}, 'human', '')
        self.assertIn('Reopen the parent', raised.exception.message)


if __name__ == '__main__':
    unittest.main()
