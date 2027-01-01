import calendar
import dataclasses
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from workbench import burndown, dashboard
from workbench.errors import Problem
from workbench.store import Store

DAY = 86400
NOW = calendar.timegm((2026, 12, 15, 12, 0, 0))
TZ = -300
LOCAL_MIDNIGHT = calendar.timegm((2026, 12, 15, 5, 0, 0))


class BurndownBench153(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'burndown.db')
        for key, status in (('app', 'active'), ('ops', 'active'), ('old', 'archived')):
            self.store.save_project({'id': key, 'name': key.title(), 'status': status}, 'human')

    def add(self, *rows: dict) -> list[str]:
        ids = []
        with self.store.transaction() as db:
            for row in rows:
                number = db.execute('SELECT coalesce(max(number), 0) + 1 FROM tasks').fetchone()[0]
                key = f"{row.get('project', 'app').upper()}-{number}"
                created = row.get('created', LOCAL_MIDNIGHT - 20 * DAY + 3600)
                db.execute(
                    """INSERT INTO tasks(id,project_id,number,title,description,acceptance,status,priority,labels,
                    created_by,created_at,updated_at,completed_at,complexity,parent_id,blocker,milestone_id)
                    VALUES(?,?,?,?,'','',?,?,'[]','human',?,?,?,?,?,?,?)""",
                    (key, row.get('project', 'app'), number, row.get('title', key), row.get('status', 'done'),
                     row.get('priority', 2),
                     created, created, row.get('done'), row.get('complexity'), row.get('parent'),
                     json.dumps(row['blocker']) if row.get('blocker') else None, row.get('milestone')), )
                if row.get('claim'):
                    db.execute("INSERT INTO events(task_id,project_id,kind,actor,body,created_at) "
                        "VALUES(?,?,'claim',?,'{}',?)",
                        (key, row.get('project', 'app'), row.get('agent', 'agent-one'), row['claim']), )
                ids.append(key)
        return ids

    def build(self, project_id: str | None = None, tz: int = TZ, now: float = NOW,
              method: burndown.Method | None = None) -> dict:
        with closing(self.store.connect()) as db:
            return burndown.build(db, project_id, now, tz, method)

    def history(self, days: int = 20, complexity: int = 2) -> None:
        self.add(*[{'done': LOCAL_MIDNIGHT - d * DAY + DAY / 2, 'claim': LOCAL_MIDNIGHT - d * DAY + DAY / 2 - 3600,
             'complexity': complexity, 'created': LOCAL_MIDNIGHT - days * DAY + 1800}
            for d in range(1, days + 1)])

    def test_projection_maths_with_fixed_inputs_and_seed(self) -> None:
        steady = [(2.0, 0.0)] * 10
        self.assertEqual(burndown.simulate(steady, {'q': 10, 'none': 0}, runs=20, seed=1),
                         {'q': {'alone': [5, 5], 'arrivals': [5, 5]}, 'none': {'alone': [0, 0], 'arrivals': [0, 0]}})
        self.assertEqual(burndown.simulate([(2.0, 1.0)] * 10, {'q': 10}, runs=20, seed=1)['q']['arrivals'], [10, 10])
        self.assertEqual(burndown.simulate([(0.01, 0.0)] * 5, {'q': 10}, runs=5, seed=1)['q']['alone'], [None, None])
        lumpy = [(0.0, 0.0), (4.0, 0.0)] * 14
        self.assertEqual(burndown.simulate(lumpy, {'q': 12}, runs=400, seed=153)['q']['alone'], [6, 8])
        self.assertEqual((burndown.weights(15)[0], burndown.weights(15)[-1]), (0.5, 1.0))

    def test_done_periods_split_on_local_midnight(self) -> None:
        week_start = LOCAL_MIDNIGHT - 6 * DAY
        month_start = LOCAL_MIDNIGHT - 29 * DAY
        self.add(*[{'done': at, 'complexity': 3} for at in (
            LOCAL_MIDNIGHT, LOCAL_MIDNIGHT - 1, week_start, week_start - 1, month_start, month_start - 1)])
        periods = {p['key']: p for p in self.build()['done']}
        counts = {key: (p['tickets'], p['previous_tickets']) for key, p in periods.items()}
        self.assertEqual(counts, {'today': (1, 1), 'week': (3, 1), 'month': (5, 1), 'all': (6, 1)})
        self.assertEqual((periods['month']['points'], periods['month']['previous_points']), (15.0, 3.0))
        self.assertEqual({p['key']: p['tickets'] for p in self.build(tz=0)['done']}['today'], 2)

    def test_cancelled_retroactive_bulk_umbrella_and_archived_work_stay_out_of_the_projection(self) -> None:
        self.history(days=20, complexity=2)
        self.add({'status': 'cancelled', 'complexity': 9, 'created': NOW - 3 * DAY})
        self.add(*[{'done': NOW - 2 * DAY + 60 * i, 'complexity': 9, 'created': NOW - 3 * DAY} for i in range(5)])
        late = self.store.create_task({'project_id': 'app', 'title': 'Done elsewhere', 'status': 'ready'}, 'agent-one')
        close = {'version': late['version'], 'status': 'done', 'result': 'Shipped',
                 'retroactive_reason': 'Shipped in another repo'}
        self.store.update_task(late['id'], close, 'agent-one', '')
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET completed_at=?, created_at=?, complexity=9 WHERE id=?',
                       (NOW - 4 * DAY, NOW - 5 * DAY, late['id']))
        parent = self.add({'status': 'ready', 'complexity': 9})[0]
        self.add({'status': 'ready', 'complexity': 3, 'parent': parent},
                 {'status': 'ready', 'complexity': 9, 'project': 'old', 'created': NOW - 2 * DAY})
        data = self.build()
        self.assertEqual(data['method']['excluded'], {'cancelled': 1, 'retroactive': 1, 'bulk': 5, 'umbrella': 1})
        self.assertEqual(data['speed']['points_per_day'], 2.0)
        ready = data['queues']['ready']
        self.assertEqual((ready['tickets'], ready['points'], ready['days'], ready['safe_days']), (1, 3.0, 2, 2))
        self.assertEqual((ready['date'], ready['safe_date']), ('2026-12-16', '2026-12-16'))
        self.assertEqual({p['key']: p['tickets'] for p in data['done']}['all'], 26)
        self.assertEqual(self.build('old')['queues']['ready']['tickets'], 1)

    def test_empty_growing_no_history_and_unsized_queues_give_messages_not_dates(self) -> None:
        self.add({'status': 'ready', 'complexity': 4, 'created': NOW - DAY})
        lone = self.build()
        self.assertEqual([lone['queues'][key]['state'] for key in ('ready', 'blocked')], ['no_history', 'empty'])
        self.assertEqual(lone['speed']['points_per_day'], 0.0)
        self.assertEqual([s['key'] for s in lone['fun']], ['oldest_open'])
        self.history(days=10, complexity=2)
        self.add({'done': NOW - 3 * DAY, 'complexity': 6, 'project': 'ops', 'claim': NOW - 3 * DAY - 600},
                 {'status': 'ready', 'project': 'ops'}, {'status': 'ready', 'project': 'app'},
                 {'status': 'blocked', 'complexity': 2,
                  'blocker': {'cause': 'x', 'reason': 'y', 'resolution': {'owner': 'user', 'action': 'z'}}})
        sized = self.build()['queues']
        ready = sized['ready']
        self.assertEqual((ready['tickets'], ready['points'], ready['estimated']), (3, 12.0, 2))
        self.assertEqual((sized['blocked_user']['tickets'], sized['blocked_other']['tickets']), (1, 0))
        self.assertEqual((sized['all']['points'], sized['blocked']['points']), (12.0, 2.0))
        self.add(*[{'status': 'ready', 'complexity': 10, 'created': NOW - d * DAY} for d in range(1, 9)])
        growing = self.build()['queues']['ready']
        self.assertGreater(growing['arrivals_per_day'], growing['points_per_day'])
        self.assertEqual((growing['state'], 'date' in growing), ('growing', False))

    def test_bench_164_bench_203_record_days_stay_out_of_the_speed_but_on_the_dashboard(self) -> None:
        self.history(days=40, complexity=2)
        record = LOCAL_MIDNIGHT - 5 * DAY
        self.add(*[{'done': record + 3600 + i, 'complexity': 10, 'claim': record, 'created': record - 30 * DAY}
                   for i in range(20)], {'status': 'ready', 'complexity': 10, 'created': record - 30 * DAY})
        data = self.build()
        ready, speed = data['queues']['ready'], data['speed']
        self.assertEqual((ready['days'], ready['date'], speed['points_per_day'], speed['outlier_days']),
                         (5, '2026-12-19', 2.0, [{'day': '2026-12-10', 'tickets': 21}]))
        self.assertEqual(next(s['value'] for s in data['fun'] if s['key'] == 'best_day'), 21)
        mean = next(m for m in burndown.METHODS if m.key == 'mean')
        kept = dataclasses.replace(mean, keep_outliers=True)
        self.assertEqual([self.build(method=m)['queues']['ready']['days'] for m in (mean, kept)], [5, 1])
        with closing(self.store.connect()) as db:
            row = next(r for r in burndown.compare(db, None, NOW, TZ) if r['key'] == 'mean')
        last = [[r['forecast'] for r in row[name]['records'][-4:]] for name in ('wanted', 'wanted_unfiltered')]
        self.assertEqual(last, [[9, 8, 7, 6], [2, 2, 2, 2]])
        self.assertEqual((row['wanted']['scored'], row['wanted_unfiltered']['typical_error']), (0, 2.0))

    def test_bench_164_urgent_work_first_p3_and_waiting_work_left_out_of_headlines(self) -> None:
        self.history(days=40, complexity=2)
        person = {'cause': 'user_input', 'resolution': {'owner': 'user'}}
        later = {'cause': 'resource', 'check_after': NOW + DAY, 'resolution': {'owner': 'agent'}}
        self.add({'status': 'ready', 'priority': 0, 'complexity': 2},
                 {'status': 'ready', 'priority': 1, 'complexity': 2},
                 {'status': 'ready', 'priority': 2, 'complexity': 4},
                 {'status': 'ready', 'priority': 3, 'complexity': 9},
                 {'status': 'blocked', 'priority': 3, 'complexity': 9, 'blocker': person},
                 {'status': 'blocked', 'priority': 2, 'complexity': 2, 'blocker': person},
                 {'status': 'blocked', 'priority': 1, 'complexity': 2, 'blocker': later},
                 {'status': 'blocked', 'priority': 2, 'complexity': 2, 'blocker': {'cause': 'dependency'}},
                 {'status': 'blocked', 'blocker': {'cause': 'release', 'resolution': {'owner': 'agent'}}})
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET created_at=? WHERE status!='done'", (LOCAL_MIDNIGHT - 40 * DAY,))
        data = self.build()
        sizes = {key: (q['tickets'], q['points']) for key, q in data['queues'].items()}
        self.assertEqual(sizes, {'urgent': (2, 4.0), 'ready': (3, 8.0), 'blocked': (3, 6.0), 'blocked_user': (1, 2.0),
                                 'blocked_other': (2, 4.0), 'all': (4, 10.0)})
        self.assertEqual(data['left_out'], {'p3': 2, 'person': 1, 'date': 1, 'release': 1})
        self.assertEqual([data['queues'][k]['days'] for k in ('urgent', 'ready', 'all')], [2, 4, 5])

    def test_bench_164_replay_scores_each_past_day_against_what_happened(self) -> None:
        self.history(days=40, complexity=2)
        self.add({'status': 'ready', 'priority': 1, 'complexity': 4, 'created': LOCAL_MIDNIGHT - 6 * DAY + 3600})
        with patch.object(burndown, 'day_index', wraps=burndown.day_index) as bench_304_day_index, \
             patch.object(burndown.Sizing, 'of', autospec=True, side_effect=burndown.Sizing.of) as bench_304_sizes:
            data = self.build()
        self.assertLess(bench_304_day_index.call_count, 1000)
        self.assertLess(bench_304_sizes.call_count, 2500)
        self.assertEqual((data['queues']['ready']['error_days'], data['queues']['urgent']['error_days']), (0.0, 2.5))
        with closing(self.store.connect()) as db:
            rows = burndown.compare(db, None, NOW, TZ)
        self.assertEqual([row['key'] for row in rows], [m.key for m in burndown.METHODS])
        today = rows[0]
        self.assertEqual((today['wanted']['typical_error'], today['wanted']['scored']), (0.0, 25))
        late = [r for r in today['urgent']['records'] if r['error'] is not None]
        self.assertEqual([(r['forecast'], r['error'], r['late']) for r in late[:2]], [(2, 4, True), (2, 3, True)])
        self.add({'status': 'ready', 'priority': 1, 'complexity': 4, 'created': LOCAL_MIDNIGHT - 12 * DAY + 3600})
        self.assertEqual(self.build()['queues']['urgent']['error_days'], 6.5)
        self.add({'status': 'ready', 'complexity': 4, 'created': NOW - 60, 'claim': NOW - 30})
        with patch.object(burndown, 'estimate', wraps=burndown.estimate) as bench_304, self.store.transaction() as db:
            db.execute("UPDATE tasks SET status='done', completed_at=? WHERE priority=1", (NOW - 60,))
            queues = burndown.build(db, None, NOW, TZ)['queues']
        self.assertEqual((queues['ready']['tickets'], queues['urgent']['error_days']), (1, 5.0))
        self.assertLessEqual(bench_304.call_count, len(queues))

    def test_bench_202_forecast_in_usage_complexity_or_count_picks_the_smallest_replay_error(self) -> None:
        self.history(days=40, complexity=2)
        self.add({'status': 'ready', 'complexity': 4, 'created': NOW - 2 * DAY})
        self.assertEqual(self.build()['method']['unit_errors']['usage'], None)
        with self.store.transaction() as db:
            done = db.execute("SELECT id, complexity FROM tasks WHERE status='done'").fetchall()
            per_point = [5] * 20 + [15] * 20
            db.executemany("INSERT INTO agent_run_loop VALUES('agent-one',?,?,?,0,'succeeded',60,?,'2026-12-01',?)",
                           [(key, key, size * per_point[i], NOW, NOW) for i, (key, size) in enumerate(done)])
        sizes = {unit: self.store.dashboard({'unit': unit, 'tz': str(TZ)})['burndown'] for unit in burndown.UNITS}
        self.assertEqual({unit: (b['method']['unit'], b['queues']['ready']['points']) for unit, b in sizes.items()},
                         {'complexity': ('complexity', 4.0), 'usage': ('usage', 40.0), 'count': ('count', 1.0)})
        self.assertEqual(sizes['usage']['method']['usage_tickets'], 40)
        chosen = self.build()['method']
        scores = chosen['unit_errors']
        self.assertEqual(scores, {'complexity': 0.0, 'usage': 0.0, 'count': 0.0})
        self.assertEqual(scores[chosen['unit']], min(scores.values()))
        with self.assertRaises(Problem):
            self.store.dashboard({'unit': 'tokens'})

    def test_bench_331_roadmap_groups_open_milestones_by_due_date_with_a_running_forecast(self) -> None:
        due = {'overdue': '2026-12-01', 'week': '2026-12-20', 'month': '2026-12-31', 'next_month': '2027-01-01',
               'undated': None, 'empty': None, 'finished': None, 'paused': None, 'mixed': None, 'closed': '2026-12-16'}
        ids = {name: self.store.save_milestone({'title': name, 'target_date': day}, 'human')['id']
               for name, day in due.items()}
        self.add(*[{'done': LOCAL_MIDNIGHT - day * DAY + DAY / 2, 'claim': LOCAL_MIDNIGHT - day * DAY, 'milestone': key}
                   for day in range(1, 21) for key in (ids['finished'], ids['finished'], None, None)])
        self.add(*[{'status': 'ready', 'milestone': ids[name]} for name in list(due)[:5] for _ in range(4)],
                 *[{'status': 'ready', 'milestone': ids[name], 'project': project}
                   for name, project in (('paused', 'old'), ('mixed', 'old'), ('mixed', 'app'))])
        self.store.save_milestone({'version': 1, 'status': 'done'}, 'human', ids['closed'])
        with patch('workbench.store.time.time', return_value=NOW):
            roadmap = self.store.roadmap({'tz': str(TZ)})
        shown = {group: [(m['title'], m['overdue'], m['open_tickets'], m['forecast']['state'], m['forecast']['date'])
                         for m in items] for group, items in roadmap['groups'].items()}
        self.assertEqual(shown, {
            'week': [('overdue', True, 4, 'ok', '2026-12-16'), ('week', False, 4, 'ok', '2026-12-18')],
            'month': [('month', False, 4, 'ok', '2026-12-20')],
            'later': [('next_month', False, 4, 'ok', '2026-12-22'), ('undated', False, 4, 'ok', '2026-12-24'),
                      ('empty', False, 0, 'no_tickets', None), ('finished', False, 0, 'nothing_left', None),
                      ('paused', False, 1, 'paused', None), ('mixed', False, 2, 'partly_paused', None)]})
        self.assertEqual([m['forecast']['late'] for m in roadmap['groups']['week']], [True, False])
        for days_ahead, expected in ((9, ('2026-12-24', '2026-12-27', '2026-12-31')),
                                     (10, ('2026-12-25', '2027-01-03', '2027-01-31')),
                                     (19, ('2027-01-03', '2027-01-10', '2027-01-31'))):
            with self.subTest(expected), patch('workbench.store.time.time', return_value=NOW + days_ahead * DAY):
                later = self.store.roadmap({'tz': str(TZ)})
                self.assertEqual((later['today'], later['week_end'], later['month_end']), expected)

    def test_fun_stats_come_from_real_history(self) -> None:
        self.history(days=3, complexity=2)
        self.add({'done': LOCAL_MIDNIGHT - DAY + 3600, 'claim': LOCAL_MIDNIGHT - DAY + 3000, 'title': 'Night fix',
                  'agent': 'night-owl', 'complexity': 5})
        stats = {s['key']: s for s in self.build()['fun']}
        self.assertEqual((stats['best_day']['value'], stats['best_day']['detail']), (2, '2026-12-14'))
        self.assertEqual((stats['streak']['value'], stats['streak']['current']), (3, 3))
        self.assertEqual((stats['peak_hour']['value'], stats['peak_hour']['tickets']), (12, 3))
        self.assertEqual((stats['fastest']['value'], stats['fastest']['detail']), (600, 'Night fix'))
        self.assertEqual((stats['busiest_agent']['detail'], stats['busiest_agent']['value']), ('agent-one', 3))
        self.assertEqual((stats['hot_project']['detail'], stats['hot_project']['value']), ('app', 3))
        self.assertEqual((stats['night_points']['value'], stats['night_points']['tickets']), (5.0, 1))
        self.assertEqual((stats['next_milestone']['value'], stats['next_milestone']['remaining']), (10, 6))

    def test_bench_165_agent_runs_group_by_family_without_ticket_names(self) -> None:
        agents = ['bullpen-coord-bullpen-BULLPEN-122', 'bullpen-coord-workbench-BENCH-9', 'claude-mac-lane',
                  'Codex-mac', 'claude-worker-7', 'nightly-APP-12', 'helper']
        self.add(*({'claim': NOW - 3600, 'agent': agent, 'done': NOW - 60} for agent in agents))
        with closing(self.store.connect()) as db:
            series = dashboard.build(db, None, NOW, TZ)['agents']['series']
        totals = {item['key']: item['total'] for item in series}
        self.assertEqual(totals, {'bullpen': 2, 'claude-mac': 1, 'codex': 1, 'claude': 1, 'nightly': 1, 'helper': 1})
