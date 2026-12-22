import sqlite3
import unittest
from datetime import UTC, datetime

from workbench import test_restrictions

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
DAY = 24 * 60 * 60


def events_db(rows: list[tuple[float, str]]) -> sqlite3.Connection:
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE events (kind TEXT, created_at REAL, body TEXT)')
    db.executemany("INSERT INTO events VALUES ('agent_block_classified', ?, ?)", rows)
    return db


class ClassificationTests(unittest.TestCase):
    def test_test_policy_reasons_are_classified_and_others_are_not(self) -> None:
        cases = [
            ('test suite breaks the Testing rules in AGENTS.md', 'test_policy'),
            ('max test lines exceeded', 'test_policy'),
            ('snapshots banned by policy', 'test_policy'),
            ('tests fail and I cannot see why', 'other'),
            ('needs Kevin to approve the deploy', 'other'),
        ]
        for reason, expected in cases:
            with self.subTest(reason=reason):
                self.assertEqual(test_restrictions.classification(reason), expected)


class RestrictionReportTests(unittest.TestCase):
    def test_counts_only_the_last_seven_days(self) -> None:
        db = events_db([
            (NOW.timestamp() - 1 * DAY, 'test_policy'),
            (NOW.timestamp() - 2 * DAY, 'other'),
            (NOW.timestamp() - 9 * DAY, 'test_policy'),
        ])
        report = test_restrictions.restriction_report(db, NOW)
        self.assertEqual((report['blocked'], report['observed']), (1, 2))
        self.assertEqual(len(report['daily']), 7)

    def test_zero_observed_reports_no_blocked_count(self) -> None:
        report = test_restrictions.restriction_report(events_db([]), NOW)
        self.assertEqual(report['observed'], 0)
        self.assertIsNone(report['blocked'])

    def test_the_clock_is_the_one_passed_in(self) -> None:
        db = events_db([(NOW.timestamp() - 1 * DAY, 'test_policy')])
        later = datetime(2027, 1, 30, tzinfo=UTC)
        self.assertEqual(test_restrictions.restriction_report(db, NOW)['observed'], 1)
        self.assertEqual(test_restrictions.restriction_report(db, later)['observed'], 0)


if __name__ == '__main__':
    unittest.main()
