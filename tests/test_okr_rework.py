import json
import unittest

import test_http

WEEK = 7 * 86400
BULLPEN = {'X-Agent': 'bullpen-coord-app-APP-1'}


def blocker(reason: str, cause: str = 'verification') -> dict:
    return {'cause': cause, 'reason': reason, 'resolution': {'owner': 'agent', 'action': 'fix it'}}


class ReworkRateBench249(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def patch(self, key: str, change: dict, extra: dict | None = None) -> None:
        version = self.call('GET', f'/api/tasks/{key}')[2]['version']
        status, _, body = self.call('PATCH', f'/api/tasks/{key}', {'version': version, **change}, extra=extra)
        self.assertEqual(status, 200, body)

    def ship(self, agent: dict = BULLPEN, weeks_ago: int = 0) -> str:
        key = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'change', 'status': 'ready'})[2]['id']
        claim = self.call('POST', f'/api/tasks/{key}/claim', {'reason': 'work'}, extra=agent)[2]
        self.patch(key, {'status': 'done', 'result': 'shipped'}, {**agent, 'X-Claim-Token': claim['claim_token']})
        with self.server.store.transaction() as db:
            db.execute('UPDATE tasks SET completed_at=completed_at-? WHERE id=?', (weeks_ago * WEEK, key))
            db.execute('UPDATE events SET created_at=created_at-? WHERE task_id=?', (weeks_ago * WEEK, key))
        return key

    def test_bench_249_weekly_rework_share_with_unknown_signal(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        clean, reopened, finding, waiting, unreadable, merged = (self.ship() for _ in range(6))
        self.patch(reopened, {'status': 'ready'})
        fix = blocker('Gauntlet finding: missing migration test')
        fix['resolution']['condition'] = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        self.patch(finding, {'status': 'blocked', 'blocker': fix})
        self.patch(waiting, {'status': 'blocked', 'blocker': blocker('waiting for the release', 'external_system')})
        self.patch(merged, {'status': 'blocked', 'blocker': blocker('Gauntlet passed, waits to ship', 'release')})
        with (store := self.server.store).transaction() as db:
            db.execute("INSERT INTO events(task_id,project_id,kind,actor,body,created_at) "
                       "VALUES (?,'app','updated','agent-one',?,strftime('%s','now'))",
                       (unreadable, json.dumps({'status': 'blocked'})))
        self.patch(older := self.ship(weeks_ago=1), {'status': 'ready'})
        self.ship(agent={'X-Agent': 'codex'})
        oldest, _, last_week, this_week = self.call('GET', '/api/okr/rework')[2]['weekly']
        self.assertEqual(tuple(this_week[key] for key in ('shipped', 'known', 'rework', 'unknown', 'rework_pct')),
                         (6, 5, 2, 1, 40.0))
        self.assertEqual({ticket['id']: ticket['rework'] for ticket in this_week['tickets']},
                         {clean: False, reopened: True, finding: True, waiting: False, unreadable: None,
                          merged: False})
        self.assertEqual((last_week['tickets'][0]['id'], last_week['rework_pct'], oldest['shipped'],
                          oldest['rework_pct']), (older, 100.0, 0, None))
        self.assertEqual(len(test_http.traced(store, store.rework_rate)), 2)
        earlier = self.ship()
        with store.transaction() as db:
            db.execute('UPDATE tasks SET completed_at=completed_at-172800 WHERE id=?', (earlier,))
            db.execute("UPDATE tasks SET work_type='research' WHERE id=?", (unreadable,))
        shipped = [row['value'] for row in self.call('GET', '/api/okr/history?metric=changes_shipped')[2]]
        self.assertEqual(shipped, [1, 0, 1], 'BENCH-326: zero days kept, research left out')
