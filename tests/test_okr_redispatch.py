import unittest

import test_http


class RedispatchBench253(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def test_count_matching_blocked_runs_once_and_exclude_changes(self) -> None:
        path = '/api/okr/redispatches'
        self.assertIsNone(self.call('GET', path)[2]['repeats'])
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        key = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'Ship', 'status': 'ready'})[2]['id']
        store, dispatch = self.server.store, dict(machine='host', coordinator='bullpen', model='agent', effort='medium')
        error = 'configuration_change_required does not preserve the existing container environment job '
        for index, reason in enumerate(['wait', 'wait', 'changed', error + '1', error + '2', 'merged', 'merged']):
            claim = store.claim({'reason': 'retry'}, 'worker', key)
            for phase in ('planning', 'implementation'):
                store.record_dispatch(key, dict(dispatch, phase=phase, run_id=str(index)), 'worker')
            blocker = dict(cause='release' if reason == 'merged' else 'verification', reason=reason,
                           resolution=dict(owner='agent', action='verify'))
            store.claim(dict(to_status='blocked', blocker=blocker), 'worker', key, claim['claim_token'], 'release')
        status, _, report = self.call('GET', path)
        self.assertEqual((status, report['repeats'], report['observed']), (200, 2, 5))
        history = [sql for sql in test_http.traced(store, self.call, 'GET', path) if 'FROM events' in sql]
        self.assertEqual((sum(day['repeats'] or 0 for day in report['daily']), len(history)), (2, 1))
        self.assertNotIn('configuration_change_required', str(report))
