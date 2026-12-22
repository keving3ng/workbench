import unittest
from unittest import mock

from workbench import mcp
from workbench.mcp import ToolCall


class StringFalseIsNotATrigger(unittest.TestCase):
    def test_bench_flags_string_false_does_not_trigger_a_schedule(self) -> None:
        call = ToolCall(args={'trigger': 'false', 'cron': '0 9 * * *'}, key='S1', token=None, data={})
        with mock.patch.object(mcp, 'request', return_value={}) as sent:
            mcp.tool_update_schedule(call)
        self.assertEqual(sent.call_args.args[0], 'PATCH')
        self.assertFalse(sent.call_args.args[1].endswith('/trigger'))

    def test_bench_flags_string_false_does_not_update_an_existing_project(self) -> None:
        call = ToolCall(args={'update': 'false', 'name': 'App'}, key='app', token=None, data={})
        with mock.patch.object(mcp, 'request', return_value={}) as sent:
            mcp.tool_save_project(call)
        self.assertEqual(sent.call_args.args[0], 'POST')


if __name__ == '__main__':
    unittest.main()
