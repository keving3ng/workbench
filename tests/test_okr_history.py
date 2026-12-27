import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store


class OkrHistoryBench212(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db.sqlite')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_same_sample_time_is_replaced_and_reads_filter_by_metric_oldest_first(self) -> None:
        sample = {'metric': 'pickup_seconds_p50', 'sampled_at': '2026-12-18T07:00:00Z'}
        self.store.write_okr_history({'rows': [{**sample, 'value': 41}]})
        self.store.write_okr_history({'rows': [{**sample, 'value': 46.5}]})
        self.store.write_okr_history({'rows': [
            {'metric': 'pickup_seconds_p50', 'sampled_at': '2026-12-18T08:00:00Z', 'value': 44},
        ]})
        rows = self.store.read_okr_history('pickup_seconds_p50')
        self.assertEqual([(row['sampled_at'], row['value']) for row in rows],
                         [('2026-12-18T07:00:00Z', 46.5), ('2026-12-18T08:00:00Z', 44.0)])
        self.store.write_okr_history({'rows': [
            {'metric': 'jonas_minutes_share_pct', 'sampled_at': '2026-12-19T07:00:00Z', 'value': 19.0},
            {'metric': 'jonas_minutes_share_pct', 'sampled_at': '2026-12-18T07:00:00Z', 'value': 12.6},
            {'metric': 'ci_minutes_per_pr_median', 'sampled_at': '2026-12-18T07:00:00Z', 'value': 1.6,
             'detail': {'n': 9}},
        ]})
        share = self.store.read_okr_history('jonas_minutes_share_pct')
        self.assertEqual([row['sampled_at'] for row in share], ['2026-12-18T07:00:00Z', '2026-12-19T07:00:00Z'])
        ci = self.store.read_okr_history('ci_minutes_per_pr_median')
        self.assertEqual(ci[0]['detail'], {'n': 9})

    def test_single_samples_read_back_as_stored(self) -> None:
        cases = (({'day': '2026-12-18', 'value': 12.6}, ('2026-12-18T00:00:00Z', '2026-12-18', 12.6)),
                 ({'sampled_at': '2026-12-18T07:00:00Z', 'value': None}, ('2026-12-18T07:00:00Z', '2026-12-18', None)))
        for number, (sample, expected) in enumerate(cases):
            with self.subTest(sample=sample):
                self.store.write_okr_history({'rows': [{**sample, 'metric': f'metric_{number}'}]})
                row, = self.store.read_okr_history(f'metric_{number}')
                self.assertEqual((row['sampled_at'], row['day'], row['value']), expected)

    def test_bench_314_each_mcp_call_outcome_counts_toward_a_daily_success_rate(self) -> None:
        for outcome in ('ok', 'ok', 'ok', 'error', 'refused'):
            self.store.record_mcp_call({'tool': 'tasks', 'outcome': outcome}, 'codex')
        self.assertRaises(Problem, self.store.record_mcp_call, {'tool': 'tasks', 'outcome': 'maybe'}, 'codex')
        row, = self.store.read_okr_history('mcp_call_success_pct')
        self.assertEqual((row['value'], row['detail']), (60.0, {'ok': 3, 'error': 1, 'refused': 1, 'calls': 5}))
        for chars in (4000, 8000, 40000):
            self.store.record_mcp_call({'tool': 'task', 'outcome': 'ok', 'read_chars': chars}, 'codex')
        sizes = [self.store.read_okr_history(f'task_read_tokens_{name}')[0]['value'] for name in ('median', 'p90')]
        self.assertEqual(sizes, [2000, 10000])

    def test_bad_rows_are_refused_with_a_400(self) -> None:
        bad_rows = [
            {'sampled_at': '18-12-2026', 'metric': 'x', 'value': 1},
            {'sampled_at': '2026-13-45T00:00:00Z', 'metric': 'x', 'value': 1},
            {'sampled_at': '2999-01-01T00:00:00Z', 'metric': 'x', 'value': 1},
            {'day': '18-12-2026', 'metric': 'x', 'value': 1},
            {'sampled_at': '2026-12-18T07:00:00Z', 'metric': '', 'value': 1},
            {'sampled_at': '2026-12-18T07:00:00Z', 'metric': 'x', 'value': True},
            {'sampled_at': '2026-12-18T07:00:00Z', 'metric': 'x', 'value': 1, 'detail': []},
        ]
        for row in bad_rows:
            with self.subTest(row=row), self.assertRaises(Problem) as raised:
                self.store.write_okr_history({'rows': [row]})
            self.assertEqual(raised.exception.status, 400)
        self.assertEqual(self.store.read_okr_history(), [])
