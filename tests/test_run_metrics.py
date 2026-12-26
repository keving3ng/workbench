import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store

DAY_ONE = datetime(2026, 12, 15, tzinfo=UTC).timestamp()
DAY_TWO = DAY_ONE + 86400


def run(**changes: object) -> dict:
    report = {
        'run_key': 'run-1',
        'task_id': 'BENCH-176',
        'turns': 4,
        'tool_calls': 9,
        'outcome': 'succeeded',
        'duration_seconds': 120.5,
        'started_at': DAY_ONE + 3600,
    }
    report.update(changes)
    return report


class RunMetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_bench_329_run_minutes_give_median_and_longest_and_skip_runs_with_no_turns(self) -> None:
        for key, seconds, turns in (('a', 60, 1), ('b', 120, 1), ('c', 600, 1), ('idle', 9000, 0)):
            self.store.record_run(run(run_key=key, duration_seconds=seconds, turns=turns), 'leon')
        day, = self.store.run_minutes(run()['started_at'])['daily']
        self.assertEqual((day['median_minutes'], day['longest_minutes']), (2.0, 10.0))

    def test_a_successful_run_is_recorded_with_its_day(self) -> None:
        stored = self.store.record_run(run(), 'leon')
        self.assertEqual(stored['day'], '2026-12-15')
        self.assertEqual(stored['outcome'], 'succeeded')
        self.assertEqual(stored['agent'], 'leon')

    def test_a_failed_run_is_counted_as_failed_in_the_summary(self) -> None:
        self.store.record_run(run(run_key='run-1'), 'leon')
        self.store.record_run(run(run_key='run-2', outcome='failed', turns=1, tool_calls=0), 'leon')
        [row] = self.store.run_summary()
        self.assertEqual((row['runs'], row['failed'], row['turns'], row['tool_calls']), (2, 1, 5, 9))

    def test_summary_groups_by_agent_and_day(self) -> None:
        self.store.record_run(run(run_key='a'), 'leon')
        self.store.record_run(run(run_key='b'), 'chief-of-staff')
        self.store.record_run(run(run_key='c', started_at=DAY_TWO + 60), 'leon')
        rows = {(row['day'], row['agent']): row['runs'] for row in self.store.run_summary()}
        self.assertEqual(rows, {
            ('2026-12-15', 'leon'): 1,
            ('2026-12-15', 'chief-of-staff'): 1,
            ('2026-12-16', 'leon'): 1,
        })

    def test_a_run_key_is_recorded_once_per_agent(self) -> None:
        self.store.record_run(run(), 'leon')
        with self.assertRaises(Problem) as refused:
            self.store.record_run(run(), 'leon')
        self.assertEqual(refused.exception.status, 409)

    def test_two_agents_can_use_the_same_run_key(self) -> None:
        self.store.record_run(run(), 'leon')
        self.store.record_run(run(), 'chief-of-staff')
        self.assertEqual(len(self.store.run_summary()), 2)

    def test_a_report_naming_another_agent_is_refused(self) -> None:
        with self.assertRaises(Problem) as refused:
            self.store.record_run(run(agent='chief-of-staff'), 'leon')
        self.assertEqual(refused.exception.status, 403)
        self.assertEqual(self.store.run_summary(), [])

    def test_bad_reports_are_refused(self) -> None:
        bad_reports = [
            run(outcome='unknown'),
            run(turns=-1),
            run(tool_calls=True),
            run(duration_seconds=-0.5),
            run(started_at=0),
            run(run_key=''),
        ]
        for report in bad_reports:
            with self.subTest(report=report), self.assertRaises(Problem) as refused:
                self.store.record_run(report, 'leon')
            self.assertEqual(refused.exception.status, 400)


if __name__ == '__main__':
    unittest.main()
