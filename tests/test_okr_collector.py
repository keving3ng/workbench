import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from workbench import okr_collector
from workbench.store import Store

okr_github = okr_collector.load_script('okr_github.py')


class NextLink(unittest.TestCase):
    def test_returns_the_next_page_url_or_none_on_the_last_page(self) -> None:
        cases = [
            ('<https://api.github.com/x?page=2>; rel="next", <https://api.github.com/x?page=5>; rel="last"',
             'https://api.github.com/x?page=2'),
            ('<https://api.github.com/x?page=1>; rel="prev"', None),
            (None, None),
        ]
        for header, expected in cases:
            with self.subTest(header=header):
                self.assertEqual(okr_github.next_link(header), expected)


class Start(unittest.TestCase):
    def test_stays_off_without_the_github_token(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(okr_collector.start(mock.Mock()))


class CollectOnce(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db.sqlite')
        self.collect = okr_collector.load_script('okr_collect.py')
        self.collect.compute_snapshot = lambda: {
            'generated_at': '2026-12-18T08:00:00+00:00',
            'pickup_seconds_p50': 40.0,
            'pickup_seconds_p90': 65.0,
            'runner_success_by_day': [],
            'jonas_minutes_share_by_day': [{'day': '2026-12-18', 'share_pct': 12.0, 'jonas_minutes': 1.0,
                                             'github_hosted_minutes': 7.0, 'other_self_hosted_minutes': 0.0}],
            'ci_per_pr_by_day': [],
            'peak_queue_by_day': [],
            'pickup_by_day': [],
            'runner_failure_rule': 'rule',
            'ci_per_pr_rule': 'rule',
            'peak_rule': 'rule',
            'max_runners': 16,
        }

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_writes_every_row_of_the_snapshot_when_any_metric_is_due(self) -> None:
        now = datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)
        self.store.write_okr_history({'rows': [
            {'metric': 'pickup_seconds_p50', 'sampled_at': '2026-12-18T07:30:00Z', 'value': 41.0},
        ]})
        with mock.patch.object(okr_collector, 'load_script', return_value=self.collect):
            written = okr_collector.collect_once(self.store, now)
        self.assertEqual(written, 3)
        self.assertEqual([row['metric'] for row in self.store.read_okr_history('pickup_seconds_p90')],
                         ['pickup_seconds_p90'])
        self.assertEqual([row['metric'] for row in self.store.read_okr_history('jonas_minutes_share_pct')],
                         ['jonas_minutes_share_pct'])
        self.assertEqual([row['value'] for row in self.store.read_okr_history('pickup_seconds_p50')], [41.0, 40.0])


if __name__ == '__main__':
    unittest.main()
