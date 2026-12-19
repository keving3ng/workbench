import tempfile
import unittest
from pathlib import Path

from workbench.boardroom import TELEGRAM_MESSAGE_LIMIT
from workbench.store import Problem, Store


class ThreadWriteBackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def opened(self, thread: str) -> str:
        self.store.open_thread(thread, f'About {thread}', 'chief-of-staff')
        return thread

    def test_bench_179_a_thread_opens_takes_posts_records_a_decision_and_closes(self) -> None:
        thread = self.opened('pricing-review')
        self.store.post_to_thread(thread, {'author': 'leon', 'text': 'Should we raise the price?'}, 'leon')
        decision = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'chief-of-staff')
        self.store.post_to_thread(
            thread, {'author': 'chief-of-staff', 'text': 'Keep it at v1.', 'records': [decision['id']]},
            'chief-of-staff',
        )
        self.store.close_thread(thread, [decision['id']], False, 'chief-of-staff')
        read = self.store.read_thread(thread)
        self.assertEqual(read['status'], 'closed')
        self.assertEqual([post['body']['author'] for post in read['posts']], ['leon', 'chief-of-staff'])
        self.assertEqual(read['close']['body']['memory_diff'], [decision['id']])
        transcript = '\n'.join(read['telegram'])
        for expected in ('Leon: Should we raise the price?', 'Chief of Staff: Keep it at v1.', decision['id']):
            self.assertIn(expected, transcript)
        self.assertEqual(self.store.flagged_closes(), [])

    def test_bench_179_a_close_is_flagged_only_without_a_diff_or_a_nothing_changed_statement(self) -> None:
        decision = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'chief-of-staff')
        for memory_diff, no_changes, flagged in (([decision['id']], False, False), ([], True, False),
                                                  ([], False, True)):
            with self.subTest(memory_diff=memory_diff, no_changes=no_changes):
                thread = self.opened(f'thread-{memory_diff}-{no_changes}')
                closed = self.store.close_thread(thread, memory_diff, no_changes, 'chief-of-staff')
                self.assertEqual(closed['body']['flagged'], flagged)
                self.assertEqual(closed['id'] in [row['id'] for row in self.store.flagged_closes()], flagged)
                self.assertEqual('Flagged' in self.store.read_thread(thread)['telegram'][-1], flagged)

    def test_bench_179_thread_lifecycle_refusals(self) -> None:
        closed = self.opened('closed')
        self.store.close_thread(closed, [], True, 'chief-of-staff')
        live = self.opened('live')
        hello = {'author': 'leon', 'text': 'hi'}
        post, close = self.store.post_to_thread, self.store.close_thread
        cases = (
            (post, ('nope', hello, 'leon'), 404),
            (close, ('nope', [], True, 'leon'), 404),
            (post, (closed, hello, 'leon'), 409),
            (close, (closed, [], True, 'leon'), 409),
            (self.store.open_thread, (live, 'again', 'leon'), 409),
            (post, (live, {**hello, 'author': 'kevin'}, 'leon'), 400),
            (post, (live, {**hello, 'text': ' '}, 'leon'), 400),
            (post, (live, {**hello, 'records': ['BR-NOPE0000']}, 'leon'), 400),
            (close, (live, ['BR-NOPE0000'], False, 'leon'), 400),
        )
        for action, arguments, status in cases:
            with self.subTest(action=action.__name__, arguments=arguments):
                with self.assertRaises(Problem) as refused:
                    action(*arguments)
                self.assertEqual(refused.exception.status, status)
        self.assertEqual(self.store.read_thread(live)['posts'], [])

    def test_bench_179_a_long_thread_splits_into_telegram_sized_messages(self) -> None:
        thread = self.opened('long')
        for _ in range(3):
            self.store.post_to_thread(thread, {'author': 'leon', 'text': 'x' * 3000}, 'leon')
        self.store.post_to_thread(thread, {'author': 'chief-of-staff', 'text': 'y' * 9000}, 'chief-of-staff')
        messages = self.store.read_thread(thread)['telegram']
        self.assertTrue(all(len(message) <= TELEGRAM_MESSAGE_LIMIT for message in messages))
        self.assertEqual(''.join(messages).count('x'), 9000)
        self.assertEqual(''.join(messages).count('y'), 9000)

    def test_a_write_back_records_the_chief_of_staff_as_its_actor(self) -> None:
        decision = self.store.create_boardroom_record('decision', 'pricing', {'text': 'v1'}, 'chief-of-staff')
        closed = self.store.close_thread(self.opened('thread-5'), [decision['id']], False, 'chief-of-staff')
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
