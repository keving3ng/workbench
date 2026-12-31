import unittest

import test_intake

from workbench.intake import IntakeError, priority_from_hint, process_intake, work_type_for

NO_HINTS_BODY = '## Original request\n\nInvestigate faster sync.\n\n## Acceptance criteria\n\n\n\n'
BAD_HINT_BODY = '## Original request\n\nDo it.\n\n## Context and supporting links\n\n- work_type: someday\n'


class IntakeFixesBench84(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = test_intake.IntakeTests('setUp')
        self.harness.setUp()
        self.addCleanup(self.harness.doCleanups)

    def labels(self) -> set[str]:
        return {label['name'] for label in self.harness.github.issue['labels']}

    def run_import(self, **args) -> dict:
        sent = {'operation': 'import', 'issue_number': 64, **args}
        return process_intake(sent, self.harness.request, self.harness.github)

    def test_missing_or_unknown_project_is_a_coordinator_error_not_a_github_question(self) -> None:
        for args, message in (({}, 'project_id is required'), ({'project_id': 'nope'}, 'was not found')):
            with self.subTest(args=args), self.assertRaisesRegex(IntakeError, message):
                self.run_import(**args)
        self.assertFalse(any(call[0] == 'comment' for call in self.harness.github.calls))

    def test_filing_and_clarification_both_keep_the_intake_label(self) -> None:
        self.assertEqual(self.run_import(project_id='app')['status'], 'filed')
        self.assertIn('intake', self.labels())
        self.setUp()
        stranger = {'body': '<!-- workbench-intake:clarification:64:hint:work_type -->'}
        self.harness.github.issue.update(body=BAD_HINT_BODY, comments=[stranger])
        self.assertEqual(self.run_import(project_id='app')['status'], 'needs_clarification')
        self.assertEqual(self.labels(), {'intake', 'needs-clarification'})
        self.assertEqual(len(self.harness.github.issue['comments']), 2)

    def test_priority_hint_sets_priority_and_no_hint_or_acceptance_files_a_proposal(self) -> None:
        self.run_import(project_id='app')
        self.assertEqual(self.harness.task['priority'], 1)
        self.setUp()
        self.harness.github.issue['body'] = NO_HINTS_BODY
        self.run_import(project_id='app')
        self.assertEqual((self.harness.task['work_type'], self.harness.task['priority']), ('proposal', 2))

    def test_hint_helpers(self) -> None:
        self.assertEqual([priority_from_hint(hint) for hint in ('0', '3', None)], [1, 3, 2])
        self.assertEqual((work_type_for('research', ''), work_type_for(None, '  ')), ('research', 'proposal'))
        self.assertEqual(work_type_for(None, '- works offline'), 'planned')
