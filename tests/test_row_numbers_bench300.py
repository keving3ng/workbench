import unittest
from functools import partial

import test_http

from workbench.errors import Problem

LARGEST = 2**63 - 1


class RowNumbersBench300(unittest.TestCase):
    def test_bench_300_numbers_beyond_the_sqlite_range_are_refused_over_http_and_by_the_store(self) -> None:
        harness = test_http.HTTP('setUp')
        harness.setUp()
        self.addCleanup(harness.tearDown)
        for path, name, refused in (('events', 'after', LARGEST + 1), ('events', 'after', -LARGEST - 2),
                                    ('audit', 'before', LARGEST + 1)):
            with self.subTest(name=name, refused=refused):
                self.assertEqual(harness.call('GET', f'/api/{path}?{name}={LARGEST}')[0], 200)
                status, _, body = harness.call('GET', f'/api/{path}?{name}={refused}')
                self.assertEqual((status, body['error']), (400, f'{name} is too large; the maximum is {LARGEST}'))
        store, beyond = harness.server.store, {'offset': LARGEST + 1, 'q': 'widget'}
        reads = {read.__name__: partial(read, beyond) for read in (
            store.listing_page, store.interrupted_tasks, store.ready_queue, store.search_content, store.list_documents,
            store.milestones, store.list_schedules, store.list_artifacts)}
        reads |= {'events': partial(store.events, LARGEST + 1), 'audit': partial(store.audit, {'before': LARGEST + 1})}
        for name, read in reads.items():
            with self.subTest(store=name), self.assertRaisesRegex(Problem, '64-bit|must be at most') as refusal:
                read()
            self.assertEqual(refusal.exception.status, 400)


if __name__ == '__main__':
    unittest.main()
