import unittest

import test_http

WEEK = 7 * 86400
BULLPEN = {'X-Agent': 'bullpen-coord-app-APP-1'}


def usage(key: str, session: str, cost: float | None, **extra: object) -> dict:
    return {'idempotency_key': f'{session}:{key}', 'session_id': session, 'task_id': key, 'source': 'coordinator',
            'recorded_at': '2026-12-01T00:00:00Z', 'input_tokens': 10, 'output_tokens': 5,
            'cache_read_input_tokens': 100, 'cache_creation_input_tokens': 20, 'estimated_cost_usd': cost, **extra}


class ClaudeUsageBench250(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def ship(self, agent: dict = BULLPEN, weeks_ago: int = 0) -> str:
        key = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'change', 'status': 'ready'})[2]['id']
        claim = self.call('POST', f'/api/tasks/{key}/claim', {'reason': 'work'}, extra=agent)[2]
        change = {'version': self.call('GET', f'/api/tasks/{key}')[2]['version'], 'status': 'done', 'result': 'shipped'}
        status, _, body = self.call('PATCH', f'/api/tasks/{key}', change,
                                    extra={**agent, 'X-Claim-Token': claim['claim_token']})
        self.assertEqual(status, 200, body)
        with self.server.store.transaction() as db:
            db.execute('UPDATE tasks SET completed_at=completed_at-? WHERE id=?', (weeks_ago * WEEK, key))
        return key

    def test_bench_250_weekly_estimated_usage_per_shipped_change_with_unknowns(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        retried, single, unreported, unpriced = (self.ship() for _ in range(4))
        older = self.ship(weeks_ago=2)
        other = self.ship(agent={'X-Agent': 'codex'})
        store = self.server.store
        for row in (usage(retried, 's1', 1.25), usage(retried, 's2', 0.75, output_tokens=None),
                    usage(single, 's3', 4.0), usage(unpriced, 's4', None), usage(older, 's5', 3.5),
                    usage(other, 's6', 9.0)):
            self.assertEqual(store.record_usage_row(row, 'bullpen')[0], 201)
        status, _, report = self.call('GET', '/api/okr/claude-usage')
        self.assertEqual(status, 200, report)
        self.assertTrue(report['estimate'])
        oldest, two_ago, _, this_week = report['weekly']
        counts = (this_week['shipped'], this_week['known'], this_week['unknown'])
        self.assertEqual((counts, this_week['mean_usd'], this_week['total_usd']), ((4, 2, 2), 3.0, 6.0))
        tickets = {ticket['id']: (ticket['estimated_usd'], ticket['tokens']) for ticket in this_week['tickets']}
        expected = {retried: (2.0, None), single: (4.0, 135), unreported: (None, None), unpriced: (None, 135)}
        self.assertEqual(tickets, expected)
        self.assertEqual((two_ago['tickets'][0]['id'], two_ago['mean_usd']), (older, 3.5))
        self.assertEqual((oldest['shipped'], oldest['mean_usd']), (0, None))


if __name__ == '__main__':
    unittest.main()
