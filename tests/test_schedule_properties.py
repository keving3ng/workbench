"""Seeded-random property tests for recurrence parsing (BENCH-127, learning L9).

Each test draws CASES recurrences from a fixed seed, so a failure reproduces exactly.
"""
import random
import unittest
from datetime import datetime, timezone

from workbench.schedules import compute_next_run, normalize_recurrence

SEED = 20261210
CASES = 400
FIRST_TIMESTAMP = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
TIMESTAMP_SPAN_SECONDS = 3 * 365 * 86400
MAX_WAIT_SECONDS = 5 * 366 * 86400
CRON_FIELD_CHOICES = (
    ('*', '0', '30', '*/15', '5,35', '10-20', '1-59/7'),
    ('*', '0', '12', '*/6', '3,9', '8-18'),
    ('*', '1', '15', '*/10', '1,28', '5-12'),
    ('*', '1', '6', '*/3', '2,11'),
    ('*', '0', '1-5', '6', '0,6', '*/2'),
)


def random_timestamp(rng: random.Random) -> float:
    return FIRST_TIMESTAMP + rng.random() * TIMESTAMP_SPAN_SECONDS


def random_interval(rng: random.Random) -> dict:
    unit = rng.choice(('hours', 'minutes', 'seconds'))
    if unit == 'hours':
        return {'kind': 'interval', 'hours': rng.choice((1, 2, 6, 24, 36.5, 100))}
    if unit == 'minutes':
        return {'kind': 'interval', 'minutes': rng.randint(1, 5000)}
    return {'kind': 'interval', 'seconds': rng.randint(60, 200000)}


def random_daily(rng: random.Random) -> dict:
    return {'kind': 'daily', 'time': f'{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}'}


def random_cron(rng: random.Random) -> dict:
    return {'kind': 'cron', 'cron': ' '.join(rng.choice(choices) for choices in CRON_FIELD_CHOICES)}


def random_recurrence(rng: random.Random) -> dict:
    return rng.choice((random_interval, random_daily, random_cron))(rng)


class RecurrencePropertyTests(unittest.TestCase):
    def test_normalizing_twice_changes_nothing(self) -> None:
        rng = random.Random(SEED)
        for _ in range(CASES):
            raw = random_recurrence(rng)
            once = normalize_recurrence(raw)
            self.assertEqual(normalize_recurrence(once), once, raw)

    def test_next_run_is_strictly_after_now_and_within_bounds(self) -> None:
        rng = random.Random(SEED)
        for _ in range(CASES):
            raw = random_recurrence(rng)
            now = random_timestamp(rng)
            next_run = compute_next_run(raw, now)
            self.assertGreater(next_run, now, (raw, now))
            self.assertLessEqual(next_run - now, MAX_WAIT_SECONDS, (raw, now))

    def test_daily_and_cron_runs_land_on_a_whole_minute(self) -> None:
        rng = random.Random(SEED)
        for _ in range(CASES):
            raw = rng.choice((random_daily, random_cron))(rng)
            next_run = compute_next_run(raw, random_timestamp(rng))
            self.assertEqual(next_run % 60, 0, raw)

    def test_daily_run_has_the_requested_time(self) -> None:
        rng = random.Random(SEED)
        for _ in range(CASES):
            raw = random_daily(rng)
            fired = datetime.fromtimestamp(compute_next_run(raw, random_timestamp(rng)), tz=timezone.utc)
            self.assertEqual(f'{fired.hour:02d}:{fired.minute:02d}', raw['time'])
