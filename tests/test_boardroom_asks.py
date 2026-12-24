import tempfile
import time
import unittest
from pathlib import Path

from workbench.boardroom import AskResolution
from workbench.store import Problem, Store


def ask_body(deadline_offset: float) -> dict:
    return {
        'what': 'Raise the trial price',
        'why': 'Conversion is flat at the current price',
        'default_action': 'keep the current price',
        'deadline': time.time() + deadline_offset,
    }


class AskApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_agent_cannot_resolve_an_ask(self) -> None:
        ask = self.store.create_ask(ask_body(3600), 'pm')
        with self.assertRaises(Problem) as refused:
            self.store.resolve_ask(ask['id'], ask['body']['version'], 'approved', 'pm', human=False)
        self.assertEqual(refused.exception.status, 403)
        self.assertEqual(self.store.search_boardroom_records('ask_resolution'), [])

    def test_stale_version_is_refused(self) -> None:
        first = self.store.create_ask(ask_body(3600), 'pm')
        self.store.create_ask(ask_body(3600), 'pm', supersedes=first['id'])
        with self.assertRaises(Problem) as refused:
            self.store.resolve_ask(first['id'], 1, 'approved', 'kevin', human=True)
        self.assertEqual(refused.exception.status, 409)
        self.assertRaises(Problem, self.store.resolve_ask, first['id'], True, 'approved', 'kevin', human=True)

    def test_second_approval_of_the_same_version_is_idempotent(self) -> None:
        ask = self.store.create_ask(ask_body(3600), 'pm')
        request = AskResolution(ask['id'], 1, 'approved', 'kevin', 'Dana')
        first = self.store.resolve_request(request, human=True)
        again = self.store.resolve_request(request, human=True)
        self.assertEqual((first['id'], first['body']['reported_approver']), (again['id'], 'Dana'))

    def test_a_lost_reply_retry_returns_the_first_record_after_the_version_moves_on(self) -> None:
        first = self.store.create_ask(ask_body(3600), 'pm')
        recorded = self.store.resolve_ask(first['id'], 1, 'approved', 'kevin', human=True)
        self.store.create_ask(ask_body(3600), 'pm', supersedes=first['id'])
        again = self.store.resolve_ask(first['id'], 1, 'approved', 'kevin', human=True)
        self.assertEqual(again['id'], recorded['id'])

    def test_a_different_outcome_on_the_same_version_is_refused(self) -> None:
        ask = self.store.create_ask(ask_body(3600), 'pm')
        self.store.resolve_ask(ask['id'], 1, 'approved', 'kevin', human=True)
        with self.assertRaises(Problem) as refused:
            self.store.resolve_ask(ask['id'], 1, 'rejected', 'kevin', human=True)
        self.assertEqual(refused.exception.status, 409)

    def test_an_expired_ask_does_not_approve(self) -> None:
        ask = self.store.create_ask(ask_body(-1), 'pm')
        with self.assertRaises(Problem) as refused:
            self.store.resolve_ask(ask['id'], 1, 'approved', 'kevin', human=True)
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual(self.store.search_boardroom_records('ask_resolution'), [])

    def test_an_ask_missing_a_field_is_refused(self) -> None:
        body = ask_body(3600)
        del body['why']
        with self.assertRaises(Problem):
            self.store.create_ask(body, 'pm')

    def test_an_edit_gets_a_new_version_that_needs_its_own_approval(self) -> None:
        first = self.store.create_ask(ask_body(3600), 'pm')
        second = self.store.create_ask(ask_body(3600), 'pm', supersedes=first['id'])
        self.assertEqual(second['body']['version'], 2)
        self.store.resolve_ask(second['id'], 2, 'approved', 'kevin', human=True)
        self.assertEqual(len(self.store.search_boardroom_records('ask_resolution')), 1)

    def test_open_asks_lists_only_unresolved_live_asks_for_kevin(self) -> None:
        open_ask = self.store.create_ask(ask_body(3600), 'pm')
        resolved = self.store.create_ask(ask_body(3600), 'pm')
        self.store.resolve_ask(resolved['id'], 1, 'approved', 'kevin', human=True)
        ids = [item['id'] for item in self.store.list_open_asks(human=True)]
        self.assertEqual(ids, [open_ask['id']])

    def test_agents_cannot_list_open_asks(self) -> None:
        self.store.create_ask(ask_body(3600), 'pm')
        with self.assertRaises(Problem) as refused:
            self.store.list_open_asks(human=False)
        self.assertEqual(refused.exception.status, 403)

    def test_expired_asks_are_not_listed(self) -> None:
        self.store.create_ask(ask_body(-1), 'pm')
        self.assertEqual(self.store.list_open_asks(human=True), [])


if __name__ == '__main__':
    unittest.main()
