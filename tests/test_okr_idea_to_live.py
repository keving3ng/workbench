import unittest

import test_http

HOUR = 3600
WEEK = 7 * 86400
BULLPEN = {'X-Agent': 'bullpen-coord-app-APP-1'}


class IdeaToLiveBench247(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def ship(self, age_hours: float, release: str | None, agent: dict = BULLPEN, weeks_ago: int = 0) -> str:
        task = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'change', 'status': 'ready'})[2]
        claim = self.call('POST', f"/api/tasks/{task['id']}/claim", {}, extra=agent)[2]
        token = {**agent, 'X-Claim-Token': claim['claim_token']}
        receipt = {'commit_sha': 'abc', 'branch': 'main', 'health_status': 'healthy', 'release_id': release}
        self.assertEqual(self.call('POST', f"/api/tasks/{task['id']}/delivery", receipt, extra=token)[0], 201)
        done = {'version': claim['version'], 'status': 'done', 'result': 'shipped'}
        self.assertEqual(self.call('PATCH', f"/api/tasks/{task['id']}", done, extra=token)[0], 200)
        with self.server.store.transaction() as db:
            db.execute('UPDATE tasks SET created_at=created_at-?, completed_at=completed_at-? WHERE id=?',
                       (age_hours * HOUR, weeks_ago * WEEK, task['id']))
        return task['id']

    def test_bench_247_weekly_median_idea_to_live_with_unknown_weeks(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        linked = [self.ship(30, 'rel-1'), self.ship(10, 'rel-2'), self.ship(2, 'rel-3')]
        missing = self.ship(5, None)
        self.ship(50, 'rel-4', agent={'X-Agent': 'codex-lane'})
        self.ship(8, '', weeks_ago=1)
        status, _, report = self.call('GET', '/api/okr/idea-to-live')
        self.assertEqual(status, 200, report)
        self.assertIn('release_id', report['rule'])
        oldest, _, last_week, this_week = report['weekly']
        self.assertEqual((this_week['median_hours'], this_week['linked'], this_week['missing_release']), (10.0, 3, 1))
        hours = {ticket['id']: ticket['hours'] for ticket in this_week['tickets']}
        self.assertEqual(hours, {linked[0]: 30.0, linked[1]: 10.0, linked[2]: 2.0, missing: None})
        self.assertEqual((last_week['median_hours'], last_week['shipped'], last_week['missing_release']), (None, 1, 1))
        self.assertEqual((oldest['median_hours'], oldest['shipped']), (None, 0))
        with self.server.store.transaction() as db:
            db.execute('UPDATE tasks SET result=? WHERE id=?', (f'Live in release {"a1" * 16}', missing))
        self.assertEqual(self.call('GET', '/api/okr/idea-to-live')[2]['weekly'][-1]['missing_release'], 0)


if __name__ == '__main__':
    unittest.main()
