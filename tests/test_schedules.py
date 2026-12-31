import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from workbench.schedules import compute_next_run, normalize_recurrence
from workbench.server import ScheduleTicker
from workbench.store import Problem, Store


class ScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db_path = Path(self.directory.name) / 'workbench.db'
        self.store = Store(self.db_path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.store.save_project({'id': 'ops', 'name': 'Ops'}, 'human')

    def test_recurrence_normalization_and_calculation(self) -> None:
        base = datetime(2026, 11, 13, 1, 30, 0, tzinfo=timezone.utc).timestamp()

        for rule, field, value, gap in (({'kind': 'interval', 'hours': 6}, 'seconds', 6 * 3600, 6 * 3600),
                ('every 45m', 'minutes', 45, 45 * 60)):
            with self.subTest(rule=rule):
                spec = normalize_recurrence(rule)
                self.assertEqual((spec['kind'], spec[field], compute_next_run(spec, base)),
                    ('interval', value, base + gap))
        for rule, expected in (({'kind': 'daily', 'time': '02:00'}, (13, 2, 0)), ('daily at 01:00', (14, 1, 0)),
                ({'kind': 'cron', 'cron': '15 */4 * * *'}, (13, 4, 15)), ('@daily', (14, 0, 0))):
            with self.subTest(rule=rule):
                self.assertEqual(datetime.fromtimestamp(compute_next_run(rule, base), tz=timezone.utc),
                    datetime(2026, 11, *expected, tzinfo=timezone.utc))

        for invalid in (
            '', 'not a cron', {'kind': 'interval', 'hours': 0}, {'kind': 'daily', 'time': '25:00'},
            {'kind': 'cron', 'cron': '99 * * * *'},
        ):
            with self.assertRaises(Problem):
                normalize_recurrence(invalid)

    def create_daily(self, **extra: object) -> dict:
        data = {'project_id': 'app', 'title': 'Clock check', 'recurrence': 'daily at 01:00', **extra}
        return self.store.create_schedule(data, 'human')

    def skipped(self, *schedules: dict) -> list[bool]:
        rows = {item['name']: item['skipped'] for item in self.store.heartbeats(0)['items']}
        return [rows['schedule:' + sched['id']] for sched in schedules]

    def test_bench_270_bad_clock_values_and_never_matching_cron_are_refused_before_anything_is_stored(self) -> None:
        cases = (('now', float('nan')), ('now', float('inf')), ('now', float('-inf')),
            ('now', 1e300), ('now', -5), ('now', True), ('now', 'soon'),
            ('next_run_at', float('nan')), ('next_run_at', float('inf')), ('next_run_at', 1e300),
            ('next_run_at', 'later'), ('recurrence', {'kind': 'cron', 'cron': '0 0 30 2 *'}))
        for field, value in cases:
            with self.subTest(field=field, value=value):
                with self.assertRaises(Problem) as caught:
                    self.create_daily(**{field: value})
                self.assertEqual(caught.exception.status, 400)
        self.assertEqual(self.store.list_schedules({}), [])

    def test_bench_270_429_held_runs_show_as_skipped_and_trigger_refuses_a_bad_now(self) -> None:
        sched = self.create_daily(now=1790000000.0)
        for status in ('paused', 'archived'):
            self.store.save_project({'id': status, 'name': status}, 'human')
            held = self.create_daily(project_id=status)
            self.store.save_project({'status': status, 'status_reason': 'Hold'}, 'human', status)
            later = time.time() + 2 * 86400
            self.store.tick_schedules(now=later)
            with self.assertRaisesRegex(Problem, f'is {status}'):
                self.store.trigger_schedule(held['id'])
            self.assertEqual(self.store.listing({'project_id': status}), [])
            self.assertNotIn(f"schedule:{held['id']}", self.store.heartbeats(0, now=later)['late'])
            self.assertEqual(self.skipped(held, sched), [True, False])
            with self.store.transaction() as db:
                db.execute('ALTER TABLE heartbeats DROP COLUMN skipped')
            self.store = Store(self.db_path)
            self.assertEqual(self.skipped(held, sched), [True, False])
            self.store.save_project({'status': 'active'}, 'human', status)
            self.store.tick_schedules(now=later + 86400)
            self.assertEqual(self.skipped(held, sched), [False, False])
        for value in (float('nan'), float('inf'), 'soon'):
            with self.subTest(value=value):
                with self.assertRaises(Problem) as caught:
                    self.store.trigger_schedule(sched['id'], 'human', now=value)
                self.assertEqual(caught.exception.status, 400)

    def test_bench_403_an_edit_in_any_form_keeps_the_zone_unless_one_is_sent(self) -> None:
        now = datetime(2026, 1, 5, tzinfo=timezone.utc).timestamp()
        daily, cron = {'kind': 'daily', 'time': '08:30'}, '30 8 * * *'
        toronto, utc = ('America/Toronto', now + 13.5 * 3600), (None, now + 8.5 * 3600)
        cases = (({'recurrence': daily}, toronto), ({'recurrence': 'daily at 08:30'}, toronto),
            ({'recurrence': cron}, toronto), ({'daily_time': '08:30'}, toronto), ({'cron': cron}, toronto),
            ({'recurrence': None, 'daily_time': '08:30'}, toronto),
            ({'recurrence': 'daily at 08:30 UTC'}, utc), ({'recurrence': {**daily, 'timezone': 'UTC'}}, utc))
        for change, expected in cases:
            with self.subTest(change=change):
                sched = self.create_daily(now=now, recurrence={**daily, 'time': '09:00', 'timezone': toronto[0]})
                edited = self.store.update_schedule(sched['id'], {**change, 'now': now})
                self.assertEqual((edited['recurrence'].get('timezone'), edited['next_run_at']), expected)

    def test_bench_270_missing_or_out_of_range_run_time_is_repaired_on_the_next_tick(self) -> None:
        now = 1790000000.0
        for stored in (None, 1e300):
            with self.subTest(stored=stored):
                sched = self.create_daily(now=now)
                with self.store.transaction() as db:
                    db.execute('UPDATE schedules SET next_run_at=? WHERE id=?', (stored, sched['id']))
                self.store.tick_schedules(now=now)
                with self.store.transaction() as db:
                    repaired = self.store.schedule(db, sched['id'])['next_run_at']
                self.assertIsNotNone(repaired)
                self.assertGreater(repaired, now)
                self.assertLessEqual(repaired, 100_000_000_000)

    def test_bench_270_never_matching_stored_schedule_is_paused_and_others_still_spawn(self) -> None:
        now = 1790000000.0
        broken = self.create_daily(now=now, title='Broken', recurrence={'kind': 'cron', 'cron': '0 0 * * *'})
        healthy = self.create_daily(now=now, title='Healthy')
        with self.store.transaction() as db:
            db.execute("UPDATE schedules SET recurrence=json_set(recurrence, '$.cron', '0 0 30 2 *') WHERE id=?",
                       (broken['id'],))
            db.execute('UPDATE schedules SET next_run_at=? WHERE id IN (?, ?)', (now - 1, broken['id'], healthy['id']))
        spawned = self.store.tick_schedules(now=now)
        self.assertEqual([task['title'] for task in spawned], ['Healthy'])
        paused = self.store.get_schedule(broken['id'])
        self.assertEqual(paused['status'], 'paused')
        self.assertIsNone(paused['next_run_at'])
        self.assertEqual(paused['version'], broken['version'] + 1)

    def test_schedule_crud_and_validation(self) -> None:
        now = 1790000000.0
        sched = self.store.create_schedule({'project_id': 'app', 'title': 'Nightly health check',
            'description': 'Verify all services are healthy.', 'acceptance': 'Health checks pass.', 'priority': 1,
            'labels': ['ops', 'nightly'], 'work_type': 'planned', 'complexity': 2,
            'recurrence': {'kind': 'interval', 'hours': 24}, 'now': now, 'idempotency_key': 'sched-nightly-1'}, 'human')

        self.assertEqual(sched['id'], 'APP-S1')
        self.assertEqual(sched['priority'], 1)
        self.assertEqual(sched['status'], 'enabled')
        self.assertTrue(sched['enabled'])
        self.assertEqual(sched['next_run_at'], now + 86400)
        self.assertIsNone(sched['last_run_at'])
        self.assertIsNone(sched['last_task_id'])

        retry = self.store.create_schedule({
            'project_id': 'app', 'title': 'Duplicate call', 'recurrence': {'kind': 'interval', 'hours': 12},
            'idempotency_key': 'sched-nightly-1'}, 'human')
        self.assertEqual(retry['id'], sched['id'])

        for bad_priority in (0, 3, 4, -1):
            with self.assertRaises(Problem):
                self.store.create_schedule({
                    'project_id': 'app', 'title': 'Invalid priority schedule', 'priority': bad_priority,
                    'recurrence': {'kind': 'interval', 'hours': 6}}, 'human')

        paused = self.store.create_schedule({
            'project_id': 'ops', 'title': 'Weekly audit', 'priority': 2, 'enabled': False,
            'recurrence': {'kind': 'daily', 'time': '03:00'}, 'now': now}, 'human')
        self.assertEqual(paused['id'], 'OPS-S1')
        self.assertEqual(paused['status'], 'paused')
        self.assertFalse(paused['enabled'])
        self.assertIsNone(paused['next_run_at'])

        all_scheds = self.store.list_schedules()
        self.assertEqual([s['id'] for s in all_scheds], ['APP-S1', 'OPS-S1'])
        self.assertEqual([s['id'] for s in self.store.list_schedules({'project_id': 'app'})], ['APP-S1'])
        self.assertEqual([s['id'] for s in self.store.list_schedules({'enabled': True})], ['APP-S1'])
        self.assertEqual([s['id'] for s in self.store.list_schedules({'enabled': 'false'})], ['OPS-S1'])
        self.assertEqual([s['id'] for s in self.store.list_schedules({'status': 'paused'})], ['OPS-S1'])

        updated_paused = self.store.update_schedule('APP-S1', {
            'version': sched['version'], 'enabled': False, 'title': 'Nightly health check v2', 'now': now + 100,
        }, 'human')
        self.assertFalse(updated_paused['enabled'])
        self.assertEqual(updated_paused['status'], 'paused')
        self.assertEqual(updated_paused['title'], 'Nightly health check v2')

        re_enabled = self.store.update_schedule('APP-S1', {'version': updated_paused['version'], 'status': 'enabled',
            'recurrence': {'kind': 'interval', 'hours': 12}, 'now': now + 200}, 'human')
        self.assertTrue(re_enabled['enabled'])
        self.assertEqual(re_enabled['next_run_at'], now + 200 + 12 * 3600)

    def test_tick_schedules_spawns_ready_tasks_and_is_idempotent(self) -> None:
        t0 = 1790000000.0
        sched = self.store.create_schedule({'project_id': 'app', 'title': 'Run integration smoke suite',
            'description': 'Execute end-to-end smoke checks.', 'acceptance': 'All smoke checks pass.',
            'priority': 1, 'labels': ['smoke', 'ci'], 'work_type': 'planned', 'complexity': 3,
            'recurrence': {'kind': 'interval', 'hours': 4}, 'now': t0}, 'human')
        due_at = sched['next_run_at']
        self.assertEqual(due_at, t0 + 4 * 3600)

        self.assertEqual(self.store.tick_schedules(now=due_at - 1), [])

        spawned = self.store.tick_schedules(now=due_at)
        self.assertEqual(len(spawned), 1)
        task = spawned[0]
        self.assertEqual(task['id'], 'APP-1')
        self.assertEqual(task['status'], 'ready')
        self.assertEqual(task['priority'], 1)
        self.assertEqual(task['title'], 'Run integration smoke suite')
        self.assertEqual(task['labels'], ['smoke', 'ci'])
        self.assertEqual(task['complexity'], 3)
        self.assertEqual(task['source']['schedule_id'], sched['id'])
        self.assertEqual(task['source']['scheduled_for'], due_at)

        after_tick = self.store.get_schedule(sched['id'])
        self.assertEqual(after_tick['last_run_at'], due_at)
        self.assertEqual(after_tick['last_task_id'], task['id'])
        self.assertEqual(after_tick['last_task']['id'], task['id'])
        self.assertEqual(after_tick['next_run_at'], due_at + 4 * 3600)

        self.assertEqual(self.store.tick_schedules(now=due_at), [])
        self.assertEqual(len(self.store.listing({'project_id': 'app'})), 1)

        audit = self.store.audit({'project_id': 'app', 'event_type': 'schedule'})['items']
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]['task_id'], task['id'])
        self.assertEqual(audit[0]['metadata']['schedule_id'], sched['id'])
        self.assertEqual(audit[0]['metadata']['task_id'], task['id'])

    def test_background_ticker_spawns_due_schedule_automatically(self) -> None:
        now = time.time()
        sched = self.store.create_schedule({'project_id': 'app', 'title': 'Background tick test task', 'priority': 2,
            'recurrence': {'kind': 'interval', 'hours': 1}, 'next_run_at': now - 5}, 'human')
        ticker = ScheduleTicker(self.store, interval=0.05).start()
        try:
            deadline = time.time() + 2.0
            updated = self.store.get_schedule(sched['id'])
            while updated['last_task_id'] is None and time.time() < deadline:
                time.sleep(0.05)
                updated = self.store.get_schedule(sched['id'])
            self.assertIsNotNone(updated['last_task_id'])
            task = self.store.detail(updated['last_task_id'])
            self.assertEqual(task['status'], 'ready')
            self.assertEqual(task['priority'], 2)
        finally:
            ticker.stop()

    def test_schema_10_to_11_migration_backward_compatibility(self) -> None:
        existing_task = self.store.create_task({
            'project_id': 'app', 'title': 'Pre-existing v10 task', 'status': 'ready', 'priority': 2}, 'human')
        with sqlite3.connect(self.db_path) as db:
            db.execute('DROP INDEX IF EXISTS schedules_due')
            db.execute('DROP TABLE IF EXISTS schedules')
            db.execute('PRAGMA user_version=10')

        migrated = Store(self.db_path)
        self.assertEqual(migrated.schema_version, 13)
        self.assertEqual(migrated.detail(existing_task['id'])['title'], 'Pre-existing v10 task')
        sched = migrated.create_schedule({'project_id': 'app', 'title': 'Post-migration schedule', 'priority': 2,
            'recurrence': {'kind': 'interval', 'hours': 6}}, 'human')
        self.assertEqual(sched['id'], 'APP-S1')
