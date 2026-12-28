import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from workbench import okr_collector
from workbench.store import Store

okr_github = okr_collector.load_script('okr_github.py')


class NextLink(unittest.TestCase):
    def test_returns_the_next_page_url_or_none_on_the_last_page(self) -> None:
        url = 'https://api.github.com/x?page='
        for header, expected in [(f'<{url}2>; rel="next"', f'{url}2'), (f'<{url}1>; rel="prev"', None), (None, None)]:
            with self.subTest(header=header):
                self.assertEqual(okr_github.next_link(header), expected)


class Start(unittest.TestCase):
    def test_stays_off_without_the_github_token(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(okr_collector.start(mock.Mock()))


class CollectOnce(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'db.sqlite')
        self.collect = okr_collector.load_script('okr_collect.py')
        self.collect.compute_snapshot = lambda: {
            'generated_at': '2026-12-18T08:00:00+00:00',
            'pickup_seconds_p50': 40.0,
            'pickup_seconds_p90': 65.0,
            **dict.fromkeys(('runner_success_by_day', 'ci_per_pr_by_day', 'peak_queue_by_day', 'pickup_by_day'), ()),
            **dict.fromkeys(('runner_failure_rule', 'ci_per_pr_rule', 'peak_rule'), 'rule'),
            'jonas_minutes_share_by_day': [{'day': '2026-12-18', 'share_pct': 12.0, 'jonas_minutes': 1.0,
                                             'github_hosted_minutes': 7.0, 'other_self_hosted_minutes': 0.0}],
            'max_runners': 16,
        }
    def test_writes_every_row_of_the_snapshot_when_any_metric_is_due(self) -> None:
        now = datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)
        self.store.write_okr_history({'rows': [
            {'metric': 'pickup_seconds_p50', 'sampled_at': '2026-12-18T07:30:00Z', 'value': 41.0},
        ]})
        with mock.patch.object(okr_collector, 'load_script', return_value=self.collect):
            written = okr_collector.collect_once(self.store, now)
        self.assertEqual(written, 3)
        for metric in ('pickup_seconds_p90', 'jonas_minutes_share_pct'):
            self.assertEqual([row['metric'] for row in self.store.read_okr_history(metric)], [metric])
        self.assertEqual([row['value'] for row in self.store.read_okr_history('pickup_seconds_p50')], [41.0, 40.0])

    def test_bench_340_github_errors_are_retried_then_reported_and_the_run_retried_soon(self) -> None:
        bad, denied = (urllib.error.HTTPError('u', code, 'm', {}, None) for code in (502, 403))
        with mock.patch.dict(os.environ, {'GITHUB_ACTIONS_READ_TOKEN': 'token'}), \
                mock.patch.object(okr_github, 'read_page', side_effect=[bad, TimeoutError(), ({'a': 1}, None), denied]):
            self.assertEqual(okr_github.gh_json('x'), [{'a': 1}])
            self.assertRaises(urllib.error.HTTPError, okr_github.gh_json, 'x')
        with mock.patch.object(okr_collector, 'collect_once', side_effect=[bad, 3]), self.assertLogs(okr_collector.LOG):
            waited, failed = okr_collector.collect_and_record(self.store, 3600.0), okr_collector.HEALTH['last_error']
            okr_collector.collect_and_record(self.store, 3600.0)
        self.assertEqual((waited, failed, okr_collector.health([], 0.0)['last_error']), (300.0, 'HTTPError 502', None))
        rows = [{'metric': 'pickup_seconds_p50', 'recorded_at': 0.0}, {'metric': 'other', 'recorded_at': 2e4}]
        self.assertEqual([okr_collector.health(rows, now)['stalled'] for now in (60.0, 2e4)], [False, True])
        with mock.patch.dict(os.environ, {'GITHUB_ACTIONS_READ_TOKEN': 'token'}), \
                mock.patch.object(okr_collector, 'load_script', return_value=okr_github), \
                mock.patch.object(okr_github, 'read_page', side_effect=[({}, None), denied]), \
                self.assertLogs(okr_collector.LOG):
            for expected in ('ok', 'HTTPError 403'):
                okr_collector.read_github_once()
                self.assertEqual(okr_collector.health([], 0.0)['github_read'], expected)
            okr_collector.LOG.info('done')
