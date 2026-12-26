import time
import unittest

import test_http

from workbench.okr_live import LIVE_METRICS
from workbench.restarts import RestartWatch, write_restart

DAY = 86400.0


class RestartRecoveryBench213(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def report(self) -> dict:
        status, _, body = self.call('GET', '/api/okr/restarts')
        self.assertEqual(status, 200, body)
        return body

    def test_bench_213_workbench_restart_ends_at_first_health_check_and_starts_at_boot_after_reboot(self) -> None:
        now = time.time()
        self.server.restart_watch = RestartWatch(self.server.store, now - 600, now - 9000)
        self.server.restart_watch = RestartWatch(self.server.store, now - 40, now - 100)
        for path in ('/readyz', '/healthz'):
            self.assertEqual(self.call('GET', path, auth=False)[0], 200)
        first, second = sorted(self.report()['restarts'], key=lambda item: item['started_at'])
        self.assertEqual((first['start_event'], first['started_at'], first['ready_at']),
                         ('process start', now - 600, None))
        self.assertEqual((second['start_event'], second['started_at'], second['end_event']),
                         ('host boot', now - 100, 'first health check 200'))
        self.assertAlmostEqual(second['recovery_seconds'], 100, delta=5)

    def test_bench_322_live_reports_reach_the_dashboard_and_leave_the_full_history_alone(self) -> None:
        now = time.time()
        for days, seconds in ((2, 90), (2, 30), (4, 10)):
            started = now - days * DAY - seconds
            self.call('POST', '/api/okr/restarts', {
                'service': 'runner', 'started_at': started, 'start_event': 'systemd start',
                'ready_at': started + seconds, 'end_event': 'first job started'})
        milliseconds = now * 1000
        with self.server.store.transaction() as db:
            write_restart(db, {'service': 'runner', 'started_at': milliseconds, 'start_event': 'systemd start',
                               'ready_at': milliseconds + 1, 'end_event': 'first job started'}, 'old-reporter')
        refused = self.call('POST', '/api/okr/restarts', {
            'service': 'runner', 'started_at': milliseconds, 'start_event': 'systemd start'})
        self.assertEqual(refused[0], 400)
        summary = self.call('GET', '/api/okr/summary')[2]
        self.assertTrue(summary['collector']['stalled'])
        entries = {entry['metric']: entry for entry in summary['okrs']}
        recovery = entries['restart_recovery_seconds_mean']
        self.assertEqual((recovery['value'], recovery['live']), (60.0, True))
        for metric in LIVE_METRICS:
            with self.subTest(metric=metric):
                status, _, rows = self.call('GET', f'/api/okr/history?metric={metric}')
                self.assertEqual(status, 200, rows)
                self.assertEqual([row['day'] for row in rows], sorted(row['day'] for row in rows))
                self.assertIn(metric, entries)
        self.assertEqual(self.call('GET', '/api/okr/history')[2], [])

    def test_bench_213_reported_restarts_give_the_30_day_mean_and_keep_the_first_end(self) -> None:
        now = time.time()
        posts = [
            {'service': 'runner', 'started_at': now - 3600, 'start_event': 'systemd start'},
            {'service': 'runner', 'started_at': now - 3600, 'start_event': 'systemd start',
             'ready_at': now - 3570, 'end_event': 'first job started'},
            {'service': 'runner', 'started_at': now - 3600, 'start_event': 'systemd start',
             'ready_at': now - 3000, 'end_event': 'first job started'},
            {'service': 'controller', 'started_at': now - 2 * DAY, 'start_event': 'host boot',
             'ready_at': now - 2 * DAY + 90, 'end_event': 'first job started'},
            {'service': 'controller', 'started_at': now - 600, 'start_event': 'container start'},
            {'service': 'controller', 'started_at': now - 40 * DAY, 'start_event': 'host boot',
             'ready_at': now - 40 * DAY + 5000, 'end_event': 'first job started'},
        ]
        for body in posts:
            self.assertEqual(self.call('POST', '/api/okr/restarts', body)[0], 201)
        late = {**posts[1], 'ready_at': now - 4000}
        self.assertEqual(self.call('POST', '/api/okr/restarts', late)[0], 400)
        report = self.report()
        self.assertEqual((report['days'], report['mean_recovery_seconds']), (30, 60.0))
        self.assertEqual((report['recovered'], report['not_recovered']), (2, 1))
        self.assertEqual([(item['service'], item['recovery_seconds']) for item in report['restarts']],
                         [('controller', None), ('runner', 30.0), ('controller', 90.0)])
        self.assertEqual(report['by_service']['runner'], {'mean_recovery_seconds': 30.0, 'restarts': 1})


if __name__ == '__main__':
    unittest.main()
