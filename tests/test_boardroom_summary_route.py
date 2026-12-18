import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.routes import RouteContext, boardroom_summary
from workbench.store import Store


class BoardroomSummaryRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def context(self, human_session: bool) -> RouteContext:
        return RouteContext(
            store=self.store,
            actor='kevin' if human_session else 'agent',
            query={},
            read_body=dict,
            has_body=lambda: False,
            human_session=human_session,
        )

    def test_summary_route_returns_the_initiative_summary_to_a_login_session(self) -> None:
        response = boardroom_summary(self.context(human_session=True))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.data, self.store.boardroom_summary(human=True))

    def test_summary_route_refuses_an_unauthenticated_caller(self) -> None:
        with self.assertRaises(Problem) as refused:
            boardroom_summary(self.context(human_session=False))
        self.assertEqual(refused.exception.status, 403)

    def test_the_store_refuses_the_summary_without_a_human(self) -> None:
        with self.assertRaises(Problem) as refused:
            self.store.boardroom_summary(human=False)
        self.assertEqual(refused.exception.status, 403)


if __name__ == '__main__':
    unittest.main()
