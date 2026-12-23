import unittest
from unittest import mock

from workbench import mcp
from workbench.mcp import ToolCall


class StringFalseIsNotATrigger(unittest.TestCase):
    def test_bench_flags_string_false_neither_triggers_a_schedule_nor_updates_a_project(self) -> None:
        schedule = (mcp.tool_update_schedule, 'S1', {'trigger': 'false'}, ('PATCH', '/api/schedules/S1'))
        project = (mcp.tool_save_project, 'app', {'update': 'false', 'name': 'App'}, ('POST', '/api/projects'))
        for tool, key, args, expected in (schedule, project):
            with self.subTest(key), mock.patch.object(mcp, 'request', return_value={}) as sent:
                tool(ToolCall(args=args, key=key, token=None, data={}))
                self.assertEqual(sent.call_args.args[:2], expected)


if __name__ == '__main__':
    unittest.main()
