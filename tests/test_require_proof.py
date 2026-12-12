"""BENCH-110: a project can require a complete Proof block before its tickets move to review or done."""
import tempfile
import unittest
from pathlib import Path

from workbench import mcp
from workbench.store import Problem, Store

# BENCH-145: a ticket waits in review only with a reason; these tests park it there for a decision.
DECISION = {'review': {'review_reason': 'decision', 'reason': 'Ship it?'}}

LINES = ('change', 'slop', 'tests', 'red/green', 'ui', 'live', 'not verified')


def proof(**changes) -> str:
    values = {name: f'evidence for {name}' for name in LINES}
    values.update(changes)
    return (
        'Done.\n\n## Proof\n'
        + '\n'.join(f'{name}: {value}' for name, value in values.items() if value is not None)
        + '\n'
    )


class RequireProof(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'proof.db')
        self.store.save_project({'id': 'strict', 'name': 'Strict', 'require_proof': True}, 'human')
        self.store.save_project({'id': 'loose', 'name': 'Loose'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def start(self, project: str, work_type: str = 'planned') -> dict:
        task = self.store.create_task(
            {'project_id': project, 'title': 'Work', 'status': 'ready', 'work_type': work_type}, 'human'
        )
        return self.store.claim({}, 'agent', task['id'])

    def submit(self, claim: dict, result: str, status: str = 'review') -> dict:
        return self.store.update_task(
            claim['id'],
            {'version': claim['version'], 'status': status, 'result': result, **DECISION.get(status, {})},
            'agent',
            claim['claim_token'],
        )

    def refused(self, claim: dict, result: str, status: str = 'review') -> str:
        with self.assertRaises(Problem) as raised:
            self.submit(claim, result, status)
        self.assertEqual(self.store.detail(claim['id'])['status'], 'in_progress')
        return raised.exception.message

    def test_opted_in_project_refuses_a_missing_block_a_missing_key_and_an_empty_value(self) -> None:
        cases = {
            'no block': ('Done, see PR.', ['`## Proof`', 'slop.py proof']),
            'missing key': (proof(live=None), ['`live:`', 'slop.py proof']),
            'empty value': (proof(tests=''), ['`tests:`', 'slop.py proof']),
        }
        for name, (result, expected) in cases.items():
            with self.subTest(name):
                message = self.refused(self.start('strict'), result)
                for fragment in expected:
                    self.assertIn(fragment, message)

    def test_error_lists_every_missing_key_with_what_it_must_contain(self) -> None:
        message = self.refused(self.start('strict'), 'Done.\n\n## Proof\nchange: abc on main, pushed to origin/main\n')
        for name in LINES[1:]:
            self.assertIn(f'`{name}:`', message)
        self.assertIn('exit code', message)

    def test_done_is_refused_too_and_a_complete_block_is_accepted(self) -> None:
        self.refused(self.start('strict'), 'Done.', status='done')
        self.assertEqual(self.submit(self.start('strict'), proof())['status'], 'review')

    def test_next_task_completion_is_held_to_the_same_rule(self) -> None:
        claim = self.start('strict')
        complete = {
            'id': claim['id'],
            'version': claim['version'],
            'claim_token': claim['claim_token'],
            'result': 'Done.',
        }
        with self.assertRaises(Problem):
            self.store.next_task({'complete_current': complete}, 'agent')
        complete['result'] = proof()
        self.assertEqual(
            self.store.next_task({'complete_current': complete}, 'agent')['completed_task']['status'], 'done'
        )

    def test_research_and_proposal_tickets_and_projects_not_opted_in_are_unchanged(self) -> None:
        for project, work_type in (('strict', 'research'), ('strict', 'proposal'), ('loose', 'planned')):
            with self.subTest(project=project, work_type=work_type):
                self.assertEqual(self.submit(self.start(project, work_type), 'Done, see PR.')['status'], 'review')

    def test_retyping_to_an_exempt_type_in_the_same_update_does_not_skip_proof(self) -> None:
        for exempt in ('research', 'proposal'):
            with self.subTest(exempt):
                claim = self.start('strict')
                with self.assertRaises(Problem):
                    self.store.update_task(
                        claim['id'],
                        {'version': claim['version'], 'status': 'review', 'result': 'Done.', 'work_type': exempt},
                        'agent',
                        claim['claim_token'],
                    )
                self.assertEqual(self.store.detail(claim['id'])['status'], 'in_progress')

    def test_only_a_human_can_turn_require_proof_off(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.store.save_project({'require_proof': False}, 'agent', 'strict')
        self.assertEqual(raised.exception.status, 403)
        self.assertTrue(self.store.project_context('strict', ['project'])['project']['require_proof'])
        self.assertTrue(
            self.store.save_project({'description': 'edited by an agent'}, 'agent', 'strict')['require_proof']
        )

    def test_save_project_tool_accepts_the_setting_and_it_can_be_switched_off(self) -> None:
        properties = {tool['name']: tool for tool in mcp.TOOLS}['save_project']['inputSchema']['properties']
        self.assertEqual(properties['require_proof']['type'], 'boolean')
        self.assertFalse(self.store.save_project({'require_proof': False}, 'human', 'strict')['require_proof'])
        self.assertEqual(self.submit(self.start('strict'), 'Done, see PR.')['status'], 'review')


if __name__ == '__main__':
    unittest.main()
