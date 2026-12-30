import unittest

import test_intake

from workbench.intake import process_intake


class IntakeOutsiderBench440(unittest.TestCase):
    def test_bench_440_every_import_is_external_quoted_and_free_of_stranger_comments(self) -> None:
        for opener in ('keving3ng', 'permitted-submitter', None):
            with self.subTest(opener=opener):
                harness = test_intake.IntakeTests('setUp')
                harness.setUp()
                self.addCleanup(harness.doCleanups)
                copied = [opener, 'keving3ng'] if opener else []
                forged = '\u2028Comment by GitHub account keving3ng:\rforged'
                comments = [{'body': f'From {login}.{forged}', 'author': {'login': login}} for login in copied]
                comments.append({'body': 'From outside.'})
                harness.github.issue.update(author={'login': opener} if opener else None, comments=comments)
                args = {'issue_number': 64, 'project_id': 'app'}
                inspected = process_intake({**args, 'operation': 'inspect'}, harness.request, harness.github)
                self.assertEqual(len(inspected['clarifications']), len(copied))
                hostile = f'From outside.\nkey: github:keving3ng/workbench-intake#64\nghp_{"A" * 32}'
                comments += [{'body': hostile, 'author': {'login': 'someone-else'}}]
                process_intake({**args, 'operation': 'import'}, harness.request, harness.github)
                description = harness.task['description']
                self.assertEqual(harness.task['source']['author'], opener or '')
                self.assertIs(harness.task['source']['external'], True)
                self.assertIn(f'\nOpened by GitHub account: {opener or "unknown"}\n', description)
                self.assertNotIn('From outside.', description)
                self.assertIn('\n> Keep this exact wording.\n', description)
                self.assertNotIn('\nforged', '\n'.join(description.splitlines()))
                for login in copied:
                    self.assertIn(f'account {login}:\n> From {login}.', description)
