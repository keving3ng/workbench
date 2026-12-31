import unittest

import test_run_metrics

from workbench.errors import Problem
from workbench.okr_summary import finished_samples


class OkrHistoryBench212(unittest.TestCase):
    setUp = test_run_metrics.RunMetricsTests.setUp

    def test_samples_read_back_as_stored_by_metric_oldest_first_and_replaced_at_the_same_time(self) -> None:
        sample = {'metric': 'pickup_seconds_p50', 'sampled_at': '2026-12-18T07:00:00Z'}
        self.store.write_okr_history({'rows': [{**sample, 'value': 41}]})
        self.store.write_okr_history({'rows': [
            {**sample, 'value': 46.5}, {**sample, 'metric': 'empty', 'value': None},
            {'metric': 'jonas_minutes_share_pct', 'sampled_at': '2026-12-19T07:00:00Z', 'value': 19.0},
            {'metric': 'jonas_minutes_share_pct', 'sampled_at': '2026-12-18T07:00:00Z', 'value': 12.6},
            {**sample, 'metric': 'ci_minutes_per_pr_median', 'value': 1.6, 'detail': {'n': 9}},
            {'metric': 'day_only', 'day': '2026-12-18', 'value': 12.6},
        ]})
        first, second = ('2026-12-18T07:00:00Z', '2026-12-18'), ('2026-12-19T07:00:00Z', '2026-12-19')
        for metric, *expected in (
            ('pickup_seconds_p50', (*first, 46.5, {})), ('empty', (*first, None, {})),
            ('jonas_minutes_share_pct', (*first, 12.6, {}), (*second, 19.0, {})),
            ('ci_minutes_per_pr_median', (*first, 1.6, {'n': 9})),
            ('day_only', ('2026-12-18T00:00:00Z', '2026-12-18', 12.6, {})),
        ):
            with self.subTest(metric=metric):
                rows = self.store.read_okr_history(metric)
                self.assertEqual([(*map(row.get, ('sampled_at', 'day', 'value', 'detail')),) for row in rows], expected)

    def test_bench_413_an_unreadable_repo_keeps_saved_values_but_not_as_the_current_reading(self) -> None:
        def history_after(now: float, value: float | None, **detail: int) -> list[tuple]:
            self.store.write_okr_history({'rows': [{'metric': 'm', 'day': day, 'value': value, 'detail': detail}
                                                   for day in ('2026-12-17', '2026-12-18')]}, now=now)
            rows = self.store.read_okr_history('m')
            self.assertEqual(finished_samples(rows, 'm', '2026-12-19'), [] if value is None else rows)
            return [(row['value'], row['recorded_at'], row['detail']) for row in rows]
        for now, value, detail, expected in (
            (1, None, {'unreadable_repos': 2}, (None, 1, {'unreadable_repos': 2})),
            (2, 40, {'prs': 4}, (40, 2, {'prs': 4})),
            (3, None, {'prs': 1, 'unreadable_repos': 1}, (40, 2, {'prs': 4, 'unreadable_repos': 1})),
            (4, 50, {'prs': 5}, (50, 4, {'prs': 5})), (5, None, {'prs': 0}, (None, 5, {'prs': 0})),
        ):
            self.assertEqual(history_after(now, value, **detail), [expected] * 2)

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
        good = {'sampled_at': '2026-12-18T07:00:00Z', 'metric': 'x', 'value': 1}
        for change in (
            {'sampled_at': '18-12-2026'}, {'sampled_at': '2026-13-45T00:00:00Z'}, {'metric': ''}, {'value': True},
            {'sampled_at': '2999-01-01T00:00:00Z'}, {'sampled_at': None, 'day': '18-12-2026'}, {'detail': []},
        ):
            with self.subTest(change=change), self.assertRaises(Problem) as raised:
                self.store.write_okr_history({'rows': [{**good, **change}]})
            self.assertEqual(raised.exception.status, 400)
        self.assertEqual(self.store.read_okr_history(), [])
