import time
import unittest

import test_http
from session_fixture import signed_in

DAY = 86400


class AgentCompletionBench216(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def finish(self, title: str, releases: int = 0) -> dict:
        task = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': title, 'status': 'ready'})[2]
        for attempt in range(releases + 1):
            claim = self.call('POST', f"/api/tasks/{task['id']}/claim", {})[2]
            token = {'X-Claim-Token': claim['claim_token']}
            if attempt < releases:
                self.assertEqual(self.call('POST', f"/api/tasks/{task['id']}/release", {}, extra=token)[0], 200)
        done = {'version': claim['version'], 'status': 'done', 'result': 'shipped'}
        status, _, body = self.call('PATCH', f"/api/tasks/{task['id']}", done, extra=token)
        self.assertEqual(status, 200, body)
        return body

    def human_edit(self, task: dict) -> None:
        body = {'version': task['version'], 'result': 'fixed by hand'}
        kevin = signed_in(self.server)
        self.assertEqual(self.call('PATCH', f"/api/tasks/{task['id']}", body, auth=False, extra=kevin)[0], 200)

    def test_bench_216_daily_rate_counts_clean_agent_completions_with_the_rule(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        self.finish('clean')
        self.finish('retried', releases=1)
        self.human_edit(self.finish('fixed'))
        old = self.finish('edited long after done')
        with self.server.store.transaction() as db:
            db.execute('UPDATE tasks SET completed_at=? WHERE id=?', (time.time() - 2 * DAY, old['id']))
        self.human_edit(old)
        by_hand = {'project_id': 'app', 'title': 'by hand', 'status': 'ready'}
        kevin = signed_in(self.server)
        human = self.call('POST', '/api/tasks', by_hand, auth=False, extra=kevin)[2]
        closed = {'version': human['version'], 'status': 'done', 'result': 'done by hand'}
        self.assertEqual(self.call('PATCH', f"/api/tasks/{human['id']}", closed, auth=False, extra=kevin)[0], 200)
        status, _, report = self.call('GET', '/api/okr/agent-completion?days=3')
        self.assertEqual(status, 200, report)
        self.assertIn('Manual fix', report['rule'])
        two_days_ago, _, today = report['daily']
        self.assertEqual({key: today[key] for key in ('done', 'clean', 'retried', 'manually_fixed', 'not_agent')},
                         {'done': 3, 'clean': 1, 'retried': 1, 'manually_fixed': 1, 'not_agent': 1})
        self.assertEqual((today['rate_pct'], today['provisional']), (33.3, True))
        settled = (two_days_ago['done'], two_days_ago['rate_pct'], two_days_ago['provisional'])
        self.assertEqual(settled, (1, 100.0, False))
        self.assertEqual((report['done'], report['clean'], report['rate_pct']), (4, 2, 50.0))


if __name__ == '__main__':
    unittest.main()
