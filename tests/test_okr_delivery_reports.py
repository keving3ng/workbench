import time
import unittest

import test_http
from session_fixture import signed_in

DAY = 86400
WEEK = 7 * 86400
BULLPEN = {'X-Agent': 'bullpen-coord-app-APP-1'}
HOUR = 3600


def usage(key: str, session: str, cost: float | None, **extra: object) -> dict:
    return {'idempotency_key': f'{session}:{key}', 'session_id': session, 'task_id': key, 'source': 'coordinator',
            'recorded_at': '2026-12-01T00:00:00Z', 'input_tokens': 10, 'output_tokens': 5,
            'cache_read_input_tokens': 100, 'cache_creation_input_tokens': 20, 'estimated_cost_usd': cost, **extra}


class ApiCase(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp


class AgentCompletionBench216(ApiCase):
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


class LapsedLeaseBench397(ApiCase):
    finish = AgentCompletionBench216.finish

    def test_bench_397_renewing_a_lapsed_lease_is_clean_but_returning_from_blocked_is_not(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        blocker = {'cause': 'dependency', 'reason': 'release', 'check_after': time.time() + DAY,
                   'resolution': {'owner': 'agent', 'action': 'ship'}}
        for title, park in (('renewed', False), ('came back', True)):
            key = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': title, 'status': 'ready'})[2]['id']
            claim = self.call('POST', f'/api/tasks/{key}/claim', {})[2]
            token = {'X-Claim-Token': claim['claim_token']}
            if park:
                body = {'to_status': 'blocked', 'blocker': blocker}
                self.assertEqual(self.call('POST', f'/api/tasks/{key}/release', body, extra=token)[0], 200)
            else:
                with self.server.store.transaction() as db:
                    db.execute('UPDATE tasks SET claim_until=? WHERE id=?', (time.time() - HOUR, key))
            status, _, again = self.call('POST', f'/api/tasks/{key}/claim', {'reason': 'finish'}, extra=token)
            self.assertEqual(status, 200, again)
            done = {'version': again['version'], 'status': 'done', 'result': 'shipped'}
            status, _, body = self.call('PATCH', f'/api/tasks/{key}', done,
                                        extra={'X-Claim-Token': again['claim_token']})
            self.assertEqual(status, 200, body)
        report = self.call('GET', '/api/okr/agent-completion?days=1')[2]
        self.assertEqual((report['done'], report['clean']), (2, 1))


class ClaudeUsageBench250(ApiCase):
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
        store.record_usage_row(usage(single, 's7', 100.0), 'claude-mac')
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


class IdeaToLiveBench247(ApiCase):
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
