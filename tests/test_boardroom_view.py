import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store


class BoardroomViewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def ticket(self, labels: list[str], status: str = 'ready') -> str:
        return self.store.create_task(
            {'project_id': 'app', 'title': 'Work', 'status': status, 'labels': labels, 'result': 'Shipped'}, 'human',
        )['id']

    def test_a_linked_ticket_stays_linked_when_it_is_retagged(self) -> None:
        linked = self.ticket(['boardroom'])
        self.store.create_boardroom_record('initiative', 'growth', {'ticket_ids': [linked]}, 'pm')
        untagged = self.ticket([])
        self.store.create_boardroom_record('initiative', 'growth-2', {'ticket_ids': [untagged]}, 'pm')
        summary = self.store.boardroom_summary(human=True)
        counts = {row['subject_key']: row['linked'] for row in summary['initiatives']}
        self.assertEqual(counts, {'growth': 1, 'growth-2': 1})

    def test_done_tickets_are_counted_in_their_initiative(self) -> None:
        finished = self.ticket(['boardroom'], status='done')
        open_ticket = self.ticket(['boardroom'])
        self.store.create_boardroom_record('initiative', 'growth', {'ticket_ids': [finished, open_ticket]}, 'pm')
        row = self.store.boardroom_summary(human=True)['initiatives'][0]
        self.assertEqual((row['linked'], row['done']), (2, 1))

    def test_tagged_tickets_with_no_initiative_are_counted_as_unlinked(self) -> None:
        self.ticket(['boardroom'])
        self.ticket(['boardroom'])
        self.ticket(['other'])
        self.assertEqual(self.store.boardroom_summary(human=True)['unlinked'], 2)

    def test_links_to_missing_tickets_are_counted_as_hidden(self) -> None:
        present = self.ticket(['boardroom'])
        self.store.create_boardroom_record(
            'initiative', 'growth', {'ticket_ids': [present, 'APP-999']}, 'pm',
        )
        summary = self.store.boardroom_summary(human=True)
        self.assertEqual(summary['hidden'], 1)
        self.assertEqual(summary['initiatives'][0]['linked'], 1)

    def test_initiative_links_must_be_ticket_id_strings(self) -> None:
        cases = [
            ('not a list', 'APP-1'),
            ('list with a number', [3]),
        ]
        for name, ticket_ids in cases:
            with self.subTest(name), self.assertRaises(Problem):
                self.store.create_boardroom_record('initiative', None, {'ticket_ids': ticket_ids}, 'pm')


if __name__ == '__main__':
    unittest.main()
