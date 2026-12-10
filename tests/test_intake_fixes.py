"""BENCH-84: process_intake keeps labels, never asks the submitter for a project, maps hints."""
import unittest

import test_intake

from workbench.intake import IntakeError, priority_from_hint, process_intake, work_type_for

NO_HINTS_BODY = (
    '## Original request\n\nInvestigate faster sync.\n\n## Acceptance criteria\n\n\n\n## Context and supporting '
    'links\n\n'
)
BAD_HINT_BODY = '## Original request\n\nDo it.\n\n## Context and supporting links\n\n- work_type: someday\n'


class IntakeFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = test_intake.IntakeTests('setUp')
        self.harness.setUp()
        self.addCleanup(self.harness.doCleanups)
        self.posted = []
        original = self.harness.request

        def recording_request(method: str, path: str, data: dict | None = None) -> object:
            if path == '/api/tasks' and method == 'POST':
                self.posted.append(data)
            return original(method, path, data)
        self.request = recording_request

    def labels(self) -> set[str]:
        return {label['name'] for label in self.harness.github.issue['labels']}

    def run_import(self, **args) -> dict:
        return process_intake({'operation': 'import', 'issue_number': 64, **args}, self.request, self.harness.github)

    def test_missing_project_is_a_coordinator_error_not_a_github_question(self) -> None:
        with self.assertRaises(IntakeError) as raised:
            self.run_import()
        self.assertIn('project_id is required', str(raised.exception))
        self.assertFalse(any(call[0] == 'comment' for call in self.harness.github.calls))

    def test_unknown_project_is_a_coordinator_error(self) -> None:
        with self.assertRaises(IntakeError):
            self.run_import(project_id='nope')
        self.assertFalse(any(call[0] == 'comment' for call in self.harness.github.calls))

    def test_clarification_keeps_intake_label(self) -> None:
        self.harness.github.issue['body'] = BAD_HINT_BODY
        result = self.run_import(project_id='app')
        self.assertEqual(result['status'], 'needs_clarification')
        self.assertEqual(self.labels(), {'intake', 'needs-clarification'})

    def test_filed_issue_keeps_intake_label(self) -> None:
        result = self.run_import(project_id='app')
        self.assertEqual(result['status'], 'filed')
        self.assertIn('intake', self.labels())

    def test_priority_hint_maps_to_priority(self) -> None:
        self.run_import(project_id='app')
        self.assertEqual(self.posted[0]['priority'], 1)

    def test_no_hint_and_no_acceptance_files_a_proposal(self) -> None:
        self.harness.github.issue['body'] = NO_HINTS_BODY
        self.run_import(project_id='app')
        self.assertEqual(self.posted[0]['work_type'], 'proposal')
        self.assertEqual(self.posted[0]['priority'], 2)

    def test_hint_helpers(self) -> None:
        self.assertEqual(priority_from_hint('0'), 1)
        self.assertEqual(priority_from_hint('3'), 3)
        self.assertEqual(priority_from_hint(None), 2)
        self.assertEqual(work_type_for('research', ''), 'research')
        self.assertEqual(work_type_for(None, '- works offline'), 'planned')
        self.assertEqual(work_type_for(None, '  '), 'proposal')


if __name__ == '__main__':
    unittest.main()
