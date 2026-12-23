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
        clean, reopened, finding, waiting, unreadable = (self.ship() for _ in range(5))
        self.patch(reopened, {'status': 'ready'})
        self.patch(finding, {'status': 'blocked', 'blocker': blocker('Gauntlet finding: missing migration test')})
        self.patch(waiting, {'status': 'blocked', 'blocker': blocker('waiting for the release', 'external_system')})
        with self.server.store.transaction() as db:
            db.execute("INSERT INTO events(task_id,project_id,kind,actor,body,created_at) "
                       "VALUES (?,'app','updated','agent-one',?,strftime('%s','now'))",
                       (unreadable, json.dumps({'status': 'blocked'})))
        older = self.ship(weeks_ago=1)
        self.patch(older, {'status': 'ready'})
        self.ship(agent={'X-Agent': 'codex'})
        status, _, report = self.call('GET', '/api/okr/rework')
        self.assertEqual(status, 200, report)
        oldest, _, last_week, this_week = report['weekly']
        counts = (this_week['shipped'], this_week['known'], this_week['rework'], this_week['unknown'])
        self.assertEqual((counts, this_week['rework_pct']), ((5, 4, 2, 1), 50.0))
        tickets = {ticket['id']: ticket['rework'] for ticket in this_week['tickets']}
        expected = {clean: False, reopened: True, finding: True, waiting: False, unreadable: None}
        self.assertEqual(tickets, expected)
        self.assertEqual((last_week['tickets'][0]['id'], last_week['rework_pct']), (older, 100.0))
        self.assertEqual((oldest['shipped'], oldest['rework_pct']), (0, None))
        store = self.server.store
        self.assertEqual(len(test_http.traced(store, store.rework_rate)), 2)
