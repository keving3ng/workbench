"""BENCH-123: the auto-done gate says why a ticket stayed in review, and offers a dry run."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.store import Problem, Store
from workbench.verified_done import PROOF_FORMAT

GOOD_PROOF = '''Done.

## Proof
change: abc1234 on main, pushed to origin/main
slop: check PASS
tests: `npm test` exit 0
red/green: n/a: not a fix
ui: n/a: no UI change
live: n/a: not a runtime change
not verified: n/a: nothing outstanding
'''
BAD_PROOF = GOOD_PROOF.replace('abc1234 on main, pushed to origin/main', 'merged').replace(
    '`npm test` exit 0', 'all tests pass'
)


class GateExplains(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'gate.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        task = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')
        self.claim = self.store.claim({}, 'agent', task['id'])

    def tearDown(self) -> None:
        self.directory.cleanup()

    def submit(self, result: str) -> dict:
        return self.store.update_task(
            self.claim['id'],
            {'version': self.claim['version'], 'status': 'review', 'result': result},
            'agent',
            self.claim['claim_token'],
        )

    def test_bench_145_submit_without_reason_is_refused_with_every_problem_and_the_exits(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.submit(BAD_PROOF)
        self.assertEqual((raised.exception.status, raised.exception.code), (400, 'review_reason_required'))
        joined = ' '.join(raised.exception.details['problems'])
        self.assertIn('change:', joined)
        self.assertIn('exit code', joined)
        for exit_named in ('blocked', 'owner is agent', 'owner user', 'user_action', 'done', 'review_reason'):
            self.assertIn(exit_named, raised.exception.message)
        self.assertEqual(self.store.detail(self.claim['id'])['status'], 'in_progress')

    def test_submit_that_auto_completes_says_so(self) -> None:
        task = self.submit(GOOD_PROOF)
        self.assertEqual(task['status'], 'done')
        self.assertIs(task['auto_done'], True)
        self.assertEqual(task['auto_done_problems'], [])

    def test_validate_proof_dry_runs_a_result_without_changing_the_task(self) -> None:
        before = self.store.detail(self.claim['id'])
        bad = self.store.validate_proof(self.claim['id'], {'result': BAD_PROOF})
        self.assertFalse(bad['would_auto_done'])
        self.assertTrue(bad['problems'])
        self.assertEqual(bad['proof_format'], PROOF_FORMAT)
        good = self.store.validate_proof(self.claim['id'], {'result': GOOD_PROOF})
        self.assertTrue(good['would_auto_done'])
        self.assertEqual(good['problems'], [])
        self.assertEqual(self.store.detail(self.claim['id'])['version'], before['version'])

    def test_validate_proof_judges_the_stored_result_by_default(self) -> None:
        self.assertIn('no `## Proof` block', ' '.join(self.store.validate_proof(self.claim['id'], {})['problems']))
        with self.assertRaises(Problem):
            self.store.validate_proof('APP-999', {})

    def test_agents_see_the_proof_format_and_the_dry_run_tool(self) -> None:
        tools = {tool['name']: tool for tool in mcp.TOOLS}
        self.assertIn(PROOF_FORMAT, tools['update_task']['description'])
        self.assertIn('validate_proof', tools)
        self.assertTrue(tools['validate_proof']['annotations']['readOnlyHint'])

    def test_validate_proof_tool_posts_to_the_dry_run_route(self) -> None:
        with patch('workbench.mcp.request', return_value={}) as request:
            mcp.call('validate_proof', {'id': 'APP-1', 'result': 'text'})
        request.assert_called_once_with('POST', '/api/tasks/APP-1/validate-proof', {'result': 'text'})
