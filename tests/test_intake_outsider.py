import unittest

import test_intake

from workbench.intake import process_intake


class IntakeOutsiderBench440(unittest.TestCase):
    def test_bench_440_only_the_owner_is_trusted_and_stranger_comments_are_dropped(self) -> None:
        for opener, external in (('keving3ng', False), ('permitted-submitter', True), (None, True)):
            with self.subTest(opener=opener):
                harness = test_intake.IntakeTests('setUp')
                harness.setUp()
                self.addCleanup(harness.doCleanups)
                copied = [opener, 'keving3ng'] if opener else []
                comments = [{'body': f'From {login}.', 'author': {'login': login}} for login in copied]
                comments.append({'body': 'From outside.'})
                harness.github.issue.update(author={'login': opener} if opener else None, comments=comments)
                args = {'issue_number': 64, 'project_id': 'app'}
                inspected = process_intake({**args, 'operation': 'inspect'}, harness.request, harness.github)
                self.assertEqual(len(inspected['clarifications']), len(copied))
                comments += [{'body': 'From outside.', 'author': {'login': 'someone-else'}}]
                process_intake({**args, 'operation': 'import'}, harness.request, harness.github)
                description = harness.task['description']
                self.assertEqual(harness.task['source']['author'], opener or '')
                self.assertIs(harness.task['source']['external'], external)
                self.assertNotIn('From outside.', description)
                for login in copied:
                    self.assertIn(f'From {login}.', description)
                    self.assertEqual(f'account {login}:\nFrom {login}.' in description, external)
