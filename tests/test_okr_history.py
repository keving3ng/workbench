"""BENCH-212 follow-up: daily OKR history rows are validated, replaced per (day, metric), and read back."""
import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store


class OkrHistory(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db.sqlite')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_same_day_and_metric_is_replaced_not_duplicated(self) -> None:
        self.store.write_okr_history({'rows': [{'day': '2026-12-18', 'metric': 'pickup_p50_seconds', 'value': 41}]})
        self.store.write_okr_history({'rows': [{'day': '2026-12-18', 'metric': 'pickup_p50_seconds', 'value': 46.5}]})
        rows = self.store.read_okr_history('pickup_p50_seconds')
        self.assertEqual([(row['day'], row['value']) for row in rows], [('2026-12-18', 46.5)])

    def test_history_reads_oldest_first_and_filters_by_metric(self) -> None:
        self.store.write_okr_history({'rows': [
            {'day': '2026-12-19', 'metric': 'jonas_minutes_share_pct', 'value': 19.0},
            {'day': '2026-12-18', 'metric': 'jonas_minutes_share_pct', 'value': 12.6},
            {'day': '2026-12-18', 'metric': 'ci_minutes_per_pr_median', 'value': 1.6, 'detail': {'n': 9}},
        ]})
        share = self.store.read_okr_history('jonas_minutes_share_pct')
        self.assertEqual([row['day'] for row in share], ['2026-12-18', '2026-12-19'])
        ci = self.store.read_okr_history('ci_minutes_per_pr_median')
        self.assertEqual(ci[0]['detail'], {'n': 9})

    def test_null_value_is_allowed_for_days_with_no_data(self) -> None:
        self.store.write_okr_history({'rows': [{'day': '2026-12-18', 'metric': 'pickup_p90_seconds', 'value': None}]})
        self.assertIsNone(self.store.read_okr_history('pickup_p90_seconds')[0]['value'])

    def test_bad_rows_are_refused_with_a_400(self) -> None:
        bad_rows = [
            {'day': '18-12-2026', 'metric': 'x', 'value': 1},
            {'day': '2026-12-18', 'metric': '', 'value': 1},
            {'day': '2026-12-18', 'metric': 'x', 'value': True},
            {'day': '2026-12-18', 'metric': 'x', 'value': 1, 'detail': []},
        ]
        for row in bad_rows:
            with self.subTest(row=row), self.assertRaises(Problem) as raised:
                self.store.write_okr_history({'rows': [row]})
            self.assertEqual(raised.exception.status, 400)
        self.assertEqual(self.store.read_okr_history(), [])


if __name__ == '__main__':
    unittest.main()
