import unittest

import test_http

HOUR = 3600
WEEK = 7 * 86400
BULLPEN = {'X-Agent': 'bullpen-coord-app-APP-1'}


def blocker(owner: str, action: str = 'answer the question') -> dict:
    return {'cause': 'user_input', 'reason': 'needs a decision', 'resolution': {'owner': owner, 'action': action}}


class WaitingOnKevinBench248(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def ticket(self) -> str:
        return self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'change', 'status': 'ready'})[2]['id']

    def claim(self, key: str, agent: dict = BULLPEN) -> dict:
        claim = self.call('POST', f'/api/tasks/{key}/claim', {'reason': 'back to it'}, extra=agent)[2]
        return {**agent, 'X-Claim-Token': claim['claim_token']}

    def release_blocked(self, key: str, owner: str) -> None:
        body = {'to_status': 'blocked', 'blocker': blocker(owner)}
        self.assertEqual(self.call('POST', f'/api/tasks/{key}/release', body, extra=self.claim(key))[0], 200)

    def patch(self, key: str, change: dict, extra: dict | None = None) -> None:
        version = self.call('GET', f'/api/tasks/{key}')[2]['version']
        status, _, body = self.call('PATCH', f'/api/tasks/{key}', {'version': version, **change}, extra=extra)
        self.assertEqual(status, 200, body)

    def wait(self, key: str, hours: float) -> None:
        with self.server.store.transaction() as db:
            db.execute('UPDATE events SET created_at=created_at-? WHERE task_id=?', (hours * HOUR, key))

    def ship(self, key: str, weeks_ago: int = 0, agent: dict = BULLPEN) -> None:
        self.patch(key, {'status': 'done', 'result': 'shipped'}, self.claim(key, agent))
        with self.server.store.transaction() as db:
            db.execute('UPDATE tasks SET completed_at=completed_at-? WHERE id=?', (weeks_ago * WEEK, key))
            db.execute('UPDATE events SET created_at=created_at-? WHERE task_id=?', (weeks_ago * WEEK, key))

    def legacy_release(self, key: str) -> None:
        with self.server.store.transaction() as db:
            db.execute("UPDATE events SET body='release' WHERE task_id=? AND kind='release'", (key,))

    def test_bench_248_weekly_time_blocked_on_kevin_with_unknown_owners(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        kevin, leon, legacy, lost = self.ticket(), self.ticket(), self.ticket(), self.ticket()
        self.release_blocked(kevin, 'user')
        self.wait(kevin, 10)
        self.patch(kevin, {'status': 'ready'})
        self.patch(leon, {'status': 'blocked', 'blocker': blocker('user', 'Leon reviews')}, self.claim(leon))
        self.wait(leon, 3)
        self.patch(leon, {'status': 'ready'})
        self.release_blocked(legacy, 'agent')
        self.wait(legacy, 2)
        self.release_blocked(legacy, 'user')
        self.legacy_release(legacy)
        self.wait(legacy, 4)
        self.release_blocked(lost, 'user')
        self.legacy_release(lost)
        self.wait(lost, 6)
        self.patch(lost, {'status': 'ready'})
        for key in (kevin, leon, legacy):
            self.ship(key)
        self.ship(lost, weeks_ago=1)
        other, codex = self.ticket(), {'X-Agent': 'codex'}
        self.patch(other, {'status': 'blocked', 'blocker': blocker('user')}, self.claim(other, codex))
        self.wait(other, 50)
        self.patch(other, {'status': 'ready'})
        self.ship(other, agent=codex)
        status, _, report = self.call('GET', '/api/okr/waiting-on-kevin')
        self.assertEqual(status, 200, report)
        oldest, _, last_week, this_week = report['weekly']
        week = (this_week['mean_hours'], this_week['total_hours'], this_week['known'], this_week['unknown'])
        self.assertEqual(week, (7.0, 14.0, 2, 1))
        tickets = {t['id']: (t['waiting_hours'], t['unknown_hours']) for t in this_week['tickets']}
        self.assertEqual(tickets, {kevin: (10.0, 0.0), leon: (None, 3.0), legacy: (4.0, 0.0)})
        lost_ticket = last_week['tickets'][0]
        self.assertEqual((last_week['mean_hours'], lost_ticket['id'], lost_ticket['unknown_hours']), (None, lost, 6.0))
        self.assertEqual((oldest['shipped'], oldest['mean_hours']), (0, None))
        store = self.server.store
        self.assertEqual(len(test_http.traced(store, store.waiting_on_kevin)), 2)
