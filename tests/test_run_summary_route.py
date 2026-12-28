import unittest

import test_run_metrics

from workbench.errors import Problem
from workbench.routes import RouteContext, agent_run_summary


class RunSummaryRouteTests(unittest.TestCase):
    setUp = test_run_metrics.RunMetricsTests.setUp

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
