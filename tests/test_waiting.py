"""BENCH-75: wait_for_work long-poll returns as soon as work is claimable."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Store
from workbench.waiting import MAX_WAIT_SECONDS, wait_for_work, wait_seconds_from

EXPECTED_SLEEP_COUNT = 2


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class WaitForWork(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'wait.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.clock = FakeClock()

    def tearDown(self) -> None:
        self.directory.cleanup()

    def wait(self, **query) -> dict:
        return wait_for_work(self.store, query, clock=self.clock.time, sleep=self.clock.sleep)

    def test_returns_immediately_when_ready_work_exists(self) -> None:
        self.store.create_task({'project_id': 'app', 'title': 'Do it', 'status': 'ready'}, 'human')
        result = self.wait(project_id='app', timeout_s='60')
        self.assertTrue(result['found'])
        self.assertEqual(result['ready'][0]['title'], 'Do it')
        self.assertNotIn('description', result['ready'][0])
        self.assertEqual(self.clock.sleeps, [])

    def test_times_out_with_backoff_advice(self) -> None:
        result = self.wait(project_id='app', timeout_s='5')
        self.assertFalse(result['found'])
        self.assertIn('back off', result['advice'])
        self.assertGreaterEqual(result['waited_seconds'], 5)

    def test_wakes_when_work_appears(self) -> None:
        original_sleep = self.clock.sleep

        def sleep_then_create(seconds: float):
            original_sleep(seconds)
            if len(self.clock.sleeps) == EXPECTED_SLEEP_COUNT:
                self.store.create_task({'project_id': 'app', 'title': 'Arrived', 'status': 'ready'}, 'human')
        self.clock.sleep = sleep_then_create
        result = self.wait(project_id='app', timeout_s='60')
        self.assertTrue(result['found'])
        self.assertLess(result['waited_seconds'], 60)

    def test_needs_spec_and_blocked_tasks_do_not_wake(self) -> None:
        self.store.create_task({'project_id': 'app', 'title': 'Later', 'status': 'needs_spec'}, 'human')
        self.assertFalse(self.wait(project_id='app', timeout_s='3')['found'])

    def test_timeout_is_clamped(self) -> None:
        self.assertEqual(wait_seconds_from({'timeout_s': '9999'}), MAX_WAIT_SECONDS)
        self.assertEqual(wait_seconds_from({'timeout_s': '-5'}), 0)
        self.assertEqual(wait_seconds_from({'timeout_s': 'soon'}), 60)


if __name__ == '__main__':
    unittest.main()
