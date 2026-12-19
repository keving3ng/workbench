import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.claim_cache import ClaimCache
from workbench.store import Store


class TransitionToolsBench195(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        folder = Path(self.directory.name)
        self.store = Store(folder / 'db.sqlite')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.cache = ClaimCache(folder / 'claims.json')
        self.env = patch.dict(os.environ, {'WORKBENCH_DB': str(folder / 'db.sqlite')})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.directory.cleanup()

    def tool(self, name: str, agent: str = 'agent-a', **arguments) -> dict:
        if 'id' in arguments and name != 'claim':
            arguments.setdefault('version', self.store.detail(arguments['id'])['version'])
        with patch.dict(os.environ, {'WORKBENCH_AGENT': agent}), patch.object(mcp, 'CLAIM_CACHE', self.cache):
            return mcp.call(name, arguments)

    def refusal(self, name: str, agent: str = 'agent-a', **arguments) -> tuple[int, dict]:
        with self.assertRaises(RuntimeError) as raised:
            self.tool(name, agent, **arguments)
        status, _, rest = str(raised.exception).partition(': ')
        return int(status.split()[1]), json.loads(rest[rest.index(' {"') + 1:])

    def task(self) -> str:
        return self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'human')['id']

    def test_bench_195_complete_and_submit_use_the_cached_claim(self) -> None:
        key = self.task()
        status, body = self.refusal('complete', id=key, result='Shipped')
        self.assertEqual((status, body['code']), (409, 'not_claimed'))
        self.assertIn('retroactive_reason', body['next_action'])
        self.tool('claim', id=key)
        self.assertEqual(self.tool('complete', id=key, result='Shipped')['status'], 'done')
        other = self.task()
        self.tool('claim', id=other)
        status, body = self.refusal('submit_for_review', id=other, result='Built it')
        self.assertEqual((status, body['code']), (400, 'review_reason_required'))
        self.assertIn('validate_proof', body['next_action'])
        submitted = self.tool('submit_for_review', id=other, result='Built it', review_reason='decision',
                              reason='Merge it?')
        self.assertEqual(submitted['status'], 'review')

    def test_bench_195_review_refusals_name_the_next_action(self) -> None:
        key = self.task()
        self.tool('claim', id=key)
        self.tool('submit_for_review', id=key, result='Built it', review_reason='decision', reason='Merge it?')
        cases = (
            ('complete', 'agent-a', {}, 'not_verified', 'withdraw'),
            ('complete', 'agent-b', {}, None, 'agent-a'),
            ('update_task', 'agent-a', {'status': 'cancelled'}, None, 'leave it in review'),
        )
        for name, agent, fields, code, action in cases:
            with self.subTest(name=name, agent=agent):
                status, body = self.refusal(name, agent, id=key, **fields)
                self.assertEqual((status, body.get('code')), (403, code))
                self.assertIn(action, body['next_action'])
        self.assertEqual(self.store.detail(key)['status'], 'review')


if __name__ == '__main__':
    unittest.main()
