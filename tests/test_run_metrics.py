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
        'agent': 'leon',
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

    def test_a_successful_run_is_recorded_with_its_day(self) -> None:
        stored = self.store.record_run(run())
        self.assertEqual(stored['day'], '2026-12-15')
        self.assertEqual(stored['outcome'], 'succeeded')

    def test_a_failed_run_is_counted_as_failed_in_the_summary(self) -> None:
        self.store.record_run(run(run_key='run-1', outcome='succeeded'))
        self.store.record_run(run(run_key='run-2', outcome='failed', turns=1, tool_calls=0))
        [row] = self.store.run_summary()
        self.assertEqual((row['runs'], row['failed'], row['turns'], row['tool_calls']), (2, 1, 5, 9))

    def test_summary_groups_by_agent_and_day(self) -> None:
        self.store.record_run(run(run_key='a', agent='leon'))
        self.store.record_run(run(run_key='b', agent='chief-of-staff'))
        self.store.record_run(run(run_key='c', agent='leon', started_at=DAY_TWO + 60))
        rows = {(row['day'], row['agent']): row['runs'] for row in self.store.run_summary()}
        self.assertEqual(rows, {
            ('2026-12-15', 'leon'): 1,
            ('2026-12-15', 'chief-of-staff'): 1,
            ('2026-12-16', 'leon'): 1,
        })

    def test_a_run_key_is_recorded_once(self) -> None:
        self.store.record_run(run())
        with self.assertRaises(Problem) as refused:
            self.store.record_run(run())
        self.assertEqual(refused.exception.status, 409)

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
                self.store.record_run(report)
            self.assertEqual(refused.exception.status, 400)


if __name__ == '__main__':
    unittest.main()
