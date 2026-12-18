import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store


class BoardroomRecordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.directory.name) / 'workbench.db'
        self.store = Store(self.db_path)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_invalid_records_are_refused(self) -> None:
        cases = [
            ('unknown kind', 'memo', 'k', {'text': 'x'}),
            ('empty subject_key', 'decision', '  ', {'text': 'x'}),
            ('body not an object', 'decision', 'k', ['not', 'an', 'object']),
        ]
        for name, kind, subject_key, body in cases:
            with self.subTest(name), self.assertRaises(Problem):
                self.store.create_boardroom_record(kind, subject_key, body, 'kevin')

    def test_second_live_decision_for_a_subject_is_refused(self) -> None:
        first = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'kevin')
        with self.assertRaises(Problem) as refused:
            self.store.create_boardroom_record('decision', 'pricing', {'text': 'v2'}, 'kevin')
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual(refused.exception.code, 'decision_subject_taken')
        live = self.store.search_boardroom_records('decision', 'pricing')
        self.assertEqual([record['id'] for record in live], [first['id']])

    def test_superseding_replaces_the_live_decision(self) -> None:
        first = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'kevin')
        second = self.store.create_boardroom_record(
            'decision', 'pricing', {'text': 'v2'}, 'chief-of-staff', supersedes=first['id'],
        )
        superseded = self.store.search_boardroom_records('decision', 'pricing', include_superseded=True)
        by_id = {record['id']: record for record in superseded}
        self.assertEqual(by_id[first['id']]['status'], 'superseded')
        self.assertEqual(by_id[first['id']]['superseded_by'], second['id'])
        self.assertEqual(by_id[second['id']]['status'], 'live')

    def test_search_hides_superseded_records_by_default(self) -> None:
        first = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'kevin')
        self.store.create_boardroom_record('decision', 'pricing', {'text': 'v2'}, 'kevin', supersedes=first['id'])
        visible = self.store.search_boardroom_records('decision', 'pricing')
        self.assertEqual([record['body'] for record in visible], [{'text': 'v2'}])

    def test_superseding_a_record_that_is_no_longer_live_is_refused(self) -> None:
        first = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'kevin')
        self.store.create_boardroom_record('decision', 'pricing', {'text': 'v2'}, 'kevin', supersedes=first['id'])
        with self.assertRaises(Problem) as refused:
            self.store.create_boardroom_record('decision', 'pricing', {'text': 'v3'}, 'kevin', supersedes=first['id'])
        self.assertEqual(refused.exception.status, 409)

    def test_generic_writes_cannot_bypass_the_ask_path(self) -> None:
        ask_body = {'what': 'x', 'why': 'y', 'default_action': 'z', 'deadline': 4102444800, 'version': 9}
        initiative = self.store.create_boardroom_record('initiative', None, {'text': 'a'}, 'pm')
        cases = [
            ('ask through the generic path', 'ask', None, ask_body, None),
            ('decision superseding an initiative', 'decision', 'pricing', {'text': 'd'}, initiative['id']),
        ]
        for name, kind, subject_key, body, supersedes in cases:
            with self.subTest(name), self.assertRaises(Problem):
                self.store.create_boardroom_record(kind, subject_key, body, 'pm', supersedes=supersedes)
        self.assertEqual(self.store.search_boardroom_records('initiative')[0]['status'], 'live')

    def test_non_decision_records_may_share_a_subject_key(self) -> None:
        self.store.create_boardroom_record('initiative', 'pricing', {'text': 'a'}, 'pm')
        self.store.create_boardroom_record('initiative', 'pricing', {'text': 'b'}, 'pm')
        self.assertEqual(len(self.store.search_boardroom_records('initiative', 'pricing')), 2)

    def test_migration_is_idempotent_on_an_existing_database(self) -> None:
        self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'kevin')
        reopened = Store(self.db_path)
        self.assertEqual(len(reopened.search_boardroom_records('decision', 'pricing')), 1)


if __name__ == '__main__':
    unittest.main()
