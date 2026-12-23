import unittest

import test_http

LARGEST = 2**63 - 1


class RowNumbersBench300(unittest.TestCase):
    def test_bench_300_event_cursors_beyond_the_sqlite_range_are_refused_over_http(self) -> None:
        harness = test_http.HTTP('setUp')
        harness.setUp()
        self.addCleanup(harness.tearDown)
        for path, name, refused in (('events', 'after', LARGEST + 1), ('events', 'after', -LARGEST - 2),
                                    ('audit', 'before', LARGEST + 1)):
            with self.subTest(name=name, refused=refused):
                self.assertEqual(harness.call('GET', f'/api/{path}?{name}={LARGEST}')[0], 200)
                status, _, body = harness.call('GET', f'/api/{path}?{name}={refused}')
                self.assertEqual((status, body['error']), (400, f'{name} is too large; the maximum is {LARGEST}'))


if __name__ == '__main__':
    unittest.main()
