import logging
import unittest
from unittest import mock

from workbench import mcp


class OutcomeReport(unittest.TestCase):
    def test_a_failed_report_is_logged_and_does_not_raise(self) -> None:
        with mock.patch('workbench.mcp.request', side_effect=OSError('connection refused')), \
                self.assertLogs('workbench.mcp', level=logging.WARNING) as logs:
            mcp.report_call_outcome('agent_loop', 'ok')
        self.assertIn('MCP call outcome not recorded for agent_loop (ok)', '\n'.join(logs.output))
