import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store


class ThreadWriteBackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_a_thread_with_a_memory_diff_is_not_flagged(self) -> None:
        decision = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'chief-of-staff')
        closed = self.store.close_thread('thread-1', [decision['id']], False, 'chief-of-staff')
        self.assertFalse(closed['body']['flagged'])
        self.assertEqual(self.store.flagged_closes(), [])

    def test_a_thread_that_says_nothing_changed_is_not_flagged(self) -> None:
        closed = self.store.close_thread('thread-2', [], True, 'chief-of-staff')
        self.assertFalse(closed['body']['flagged'])

    def test_a_thread_with_no_diff_and_no_statement_is_flagged(self) -> None:
        closed = self.store.close_thread('thread-3', [], False, 'chief-of-staff')
        self.assertTrue(closed['body']['flagged'])
        self.assertEqual([row['id'] for row in self.store.flagged_closes()], [closed['id']])

    def test_a_memory_diff_naming_missing_records_is_refused(self) -> None:
        with self.assertRaises(Problem) as refused:
            self.store.close_thread('thread-4', ['BR-NOPE0000'], False, 'chief-of-staff')
        self.assertEqual(refused.exception.status, 400)

    def test_a_write_back_records_the_chief_of_staff_as_its_actor(self) -> None:
        decision = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'chief-of-staff')
        closed = self.store.close_thread('thread-5', [decision['id']], False, 'chief-of-staff')
        self.assertEqual(decision['created_by'], 'chief-of-staff')
        self.assertEqual(closed['created_by'], 'chief-of-staff')

    def test_thread_closes_cannot_be_written_through_the_generic_path(self) -> None:
        with self.assertRaises(Problem):
            self.store.create_boardroom_record(
                'thread_close', None, {'thread': 't', 'memory_diff': [], 'no_changes': False, 'flagged': False},
                'chief-of-staff',
            )


if __name__ == '__main__':
    unittest.main()
