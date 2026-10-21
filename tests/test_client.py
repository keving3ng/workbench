"""Key-free agent HTTP requests retain attribution and claim fencing."""
import io
import os
import unittest
from unittest.mock import patch
from workbench.client import request


class Client(unittest.TestCase):
    def test_request_without_credentials_preserves_agent_and_claim(self):
        with patch.dict(os.environ, {'WORKBENCH_URL': 'http://localhost:8402', 'WORKBENCH_AGENT': 'worker'}, clear=True), patch('workbench.client.open_api', return_value=io.BytesIO(b'{"ok":true}')) as call:
            self.assertEqual(request('POST', '/api/tasks/APP-1/heartbeat', {}, 'claim-secret'), {'ok': True})
        headers = {k.lower(): v for k, v in call.call_args.args[0].header_items()}
        self.assertEqual(headers['x-agent'], 'worker')
        self.assertEqual(headers['x-claim-token'], 'claim-secret')
        self.assertNotIn('authorization', headers)
