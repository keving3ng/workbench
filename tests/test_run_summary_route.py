import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.routes import RouteContext, agent_run_summary
from workbench.store import Store


class RunSummaryRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def context(self, human_session: bool) -> RouteContext:
        return RouteContext(
            store=self.store,
            actor='kevin' if human_session else 'anonymous',
            query={},
            read_body=dict,
            has_body=lambda: False,
            human_session=human_session,
        )

    def test_run_summary_route_returns_the_metrics_to_a_login_session(self) -> None:
        response = agent_run_summary(self.context(human_session=True))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.data, {'items': self.store.run_summary()})

    def test_run_summary_route_refuses_an_anonymous_caller(self) -> None:
        with self.assertRaises(Problem) as refused:
            agent_run_summary(self.context(human_session=False))
        self.assertEqual(refused.exception.status, 403)


if __name__ == '__main__':
    unittest.main()
