import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from workbench.errors import Problem
from workbench.routes import Response, RouteContext, handle
from workbench.store import Store

KEVIN_ID = '42'


def context(store: Store, body: dict) -> RouteContext:
    return RouteContext(
        store=store, actor='bullpen-approver', query={}, read_body=lambda maximum=None: body,
        has_body=lambda: bool(body), capabilities=('boardroom_approve',), human_session=False, authenticated=True,
    )


class RejectFromBoardroomTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.ask_id = self.store.create_ask({
            'what': 'Raise the trial price', 'why': 'Flat conversion', 'default_action': 'keep',
            'deadline': time.time() + 3600,
        }, 'pm')['id']
        self.path = ['api', 'boardroom', 'asks', self.ask_id, 'resolve']
        self.env = mock.patch.dict(os.environ, {'WORKBENCH_KEVIN_TELEGRAM_ID': KEVIN_ID})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.directory.cleanup()

    def resolve(self, body: dict) -> Response:
        return handle('POST', self.path, context(self.store, body))

    def test_kevins_telegram_press_records_a_rejection(self) -> None:
        response = self.resolve({'version': 1, 'outcome': 'rejected', 'telegram_user_id': KEVIN_ID})
        self.assertEqual(response.status, 200)
        logged = self.store.connect().execute("SELECT body FROM events WHERE kind = 'ask_resolved'").fetchall()
        self.assertIn('"outcome": "rejected"', logged[-1][0])
        self.assertIn(f'"telegram_user_id": "{KEVIN_ID}"', logged[-1][0])

    def test_a_rejection_without_kevins_telegram_id_is_refused(self) -> None:
        for body in ({'version': 1, 'outcome': 'rejected'},
                     {'version': 1, 'outcome': 'rejected', 'telegram_user_id': '7'}):
            with self.subTest(body=body), self.assertRaises(Problem) as refused:
                self.resolve(body)
            self.assertEqual(refused.exception.status, 403)

    def test_a_rejection_after_an_approval_of_the_same_version_is_a_conflict(self) -> None:
        self.resolve({'version': 1, 'outcome': 'approved', 'telegram_user_id': KEVIN_ID})
        with self.assertRaises(Problem) as conflict:
            self.resolve({'version': 1, 'outcome': 'rejected', 'telegram_user_id': KEVIN_ID})
        self.assertEqual(conflict.exception.status, 409)


if __name__ == '__main__':
    unittest.main()
