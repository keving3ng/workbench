import tempfile
import time
import unittest
from pathlib import Path

from workbench.auth import AuthStore
from workbench.errors import Problem
from workbench.routes import RouteContext, handle
from workbench.store import Store
from workbench.sync_feed import START, encode_cursor


def pull(store: Store, cursor: str | None = None, capabilities: tuple | None = ('boardroom_sync',),
         human_session: bool = False, limit: str | None = None) -> dict:
    query = {key: value for key, value in (('cursor', cursor), ('limit', limit)) if value is not None}
    context = RouteContext(
        store=store, actor='boardroom', query=query, read_body=lambda maximum=None: {}, has_body=lambda: False,
        capabilities=capabilities, human_session=human_session, authenticated=True,
    )
    return handle('GET', ['api', 'boardroom', 'sync'], context).data


class BoardroomSyncTestsBench222(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'kevin')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_the_cursor_advances_and_a_changed_task_appears_in_the_next_pull(self) -> None:
        first = self.store.create_task({'project_id': 'app', 'title': 'One', 'status': 'ready'}, 'kevin')
        self.store.create_task({'project_id': 'app', 'title': 'Two', 'status': 'ready'}, 'kevin')
        self.store.record_run({
            'run_key': 'r1', 'turns': 1, 'tool_calls': 2, 'outcome': 'succeeded', 'duration_seconds': 3,
            'started_at': time.time(),
        }, 'leon')
        page = pull(self.store, limit='1')
        self.assertEqual(([t['title'] for t in page['tasks']], len(page['runs']), page['more']), (['One'], 1, True))
        page = pull(self.store, page['cursor'])
        self.assertEqual(([t['title'] for t in page['tasks']], page['runs'], page['more']), (['Two'], [], False))
        self.assertEqual(page['events'][-1]['task_id'], 'APP-2')
        idle = pull(self.store, page['cursor'])
        self.assertEqual((idle['tasks'], idle['events'], idle['runs'], idle['cursor']), ([], [], [], page['cursor']))
        claimed = self.store.claim({'agent': 'leon'}, 'leon', first['id'])
        changed = pull(self.store, idle['cursor'])
        self.assertEqual([t['id'] for t in changed['tasks']], [first['id']])
        self.assertNotIn('claim_token', changed['tasks'][0])
        self.assertNotIn(claimed['claim_token'], str(changed))

    def test_only_kevin_or_a_sync_token_reads_the_feed(self) -> None:
        self.assertEqual(pull(self.store, capabilities=None, human_session=True)['tasks'], [])
        for capabilities in (None, ('boardroom_write',)):
            with self.subTest(capabilities=capabilities), self.assertRaises(Problem) as refused:
                pull(self.store, capabilities=capabilities)
            self.assertEqual(refused.exception.status, 403)
        minted = AuthStore(self.store).mint_token({'agent': 'boardroom', 'capabilities': ['boardroom_sync']}, 'kevin')
        self.assertEqual(AuthStore(self.store).lookup_token(minted['token'])['capabilities'], ['boardroom_sync'])
        with self.assertRaises(Problem) as refused:
            handle('GET', ['api', 'boardroom', 'summary'], RouteContext(
                store=self.store, actor='boardroom', query={}, read_body=lambda maximum=None: {},
                has_body=lambda: False, capabilities=('boardroom_sync',), authenticated=True,
            ))
        self.assertEqual(refused.exception.status, 403)

    def test_a_cursor_or_limit_the_feed_did_not_issue_is_refused(self) -> None:
        beyond_sqlite = encode_cursor({**START, 'event': 2**63})
        infinite = encode_cursor({**START, 'event': float('inf')})
        for cursor, limit in (('not-a-cursor', None), ('e30=', None), (beyond_sqlite, None), (infinite, None),
                              (None, '0'), (None, 'many')):
            with self.subTest(cursor=cursor, limit=limit), self.assertRaises(Problem) as refused:
                pull(self.store, cursor, limit=limit)
            self.assertEqual(refused.exception.status, 400)


if __name__ == '__main__':
    unittest.main()
