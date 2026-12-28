import unittest
from collections.abc import Iterable
from unittest.mock import patch

from workbench import mcp
from workbench.intake import IntakeError, _read_receipt, _receipt_comment, parse_issue, process_intake


class FakeGitHub:
    def __init__(self, issue: dict):
        self.issue = dict(issue)
        self.issue.setdefault('comments', [])
        self.calls = []

    def list_open(self) -> list[dict]:
        return [self.issue]

    def get_issue(self, number: int) -> dict:
        self.calls.append(('get', number))
        return dict(self.issue, comments=list(self.issue['comments']))

    def add_comment(self, number: int, body: str) -> None:
        self.calls.append(('comment', number, body))
        self.issue['comments'].append({'body': body})

    def edit_labels(self, number: int, add: Iterable[str] = (), remove: Iterable[str] = ()) -> None:
        self.calls.append(('labels', number, tuple(add), tuple(remove)))
        labels = {x['name'] if isinstance(x, dict) else x for x in self.issue.get('labels', [])}
        labels.update(add)
        labels.difference_update(remove)
        self.issue['labels'] = [{'name': label} for label in sorted(labels)]

    def close(self, number: int) -> None:
        self.calls.append(('close', number))
        self.issue['state'] = 'CLOSED'


def idea(number: int = 64, body: str | None = None) -> dict:
    return {
        'number': number,
        'title': 'Add a safe import flow',
        'url': f'https://github.com/keving3ng/workbench-intake/issues/{number}',
        'state': 'OPEN',
        'labels': [{'name': 'intake'}],
        'body': body
        or (
            '## Original request\n\nKeep this exact wording.\n\n## Acceptance criteria\n\n- Preserve provenance\n\n## '
            'Context and supporting links\n\n- work_type: planned\n- priority_hint: 1'
        ),
    }


class IntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        environment = patch.dict('os.environ', {'WORKBENCH_URL': 'https://workbench.example.test'})
        environment.start()
        self.addCleanup(environment.stop)
        self.github = FakeGitHub(idea())
        self.tasks = []
        self.task = None

    def request(self, method: str, path: str, data: dict | None = None) -> dict:
        if path == '/api/projects':
            return {'items': [{'id': 'app'}]}
        if path.startswith('/api/projects/app/context'):
            return {'project': {'id': 'app'}}
        if path.startswith('/api/tasks?'):
            return {'items': list(self.tasks)}
        if path == '/api/tasks' and method == 'POST':
            if self.task is None:
                self.task = {'id': 'APP-12', 'project_id': data['project_id'], 'title': data['title'],
                             'description': data['description'], 'status': data['status'],
                             'source': data['source'], 'events': []}
                self.tasks.append(self.task)
            return self.task
        if path == '/api/tasks/APP-12' and method == 'GET':
            return self.task
        raise AssertionError((method, path, data))

    def test_import_creates_needs_spec_with_verbatim_request_and_verified_receipt(self) -> None:
        result = process_intake({'operation': 'import', 'issue_number': 64, 'project_id': 'app'},
                                self.request, self.github)
        self.assertEqual(result['status'], 'filed')
        self.assertEqual(result['task_id'], 'APP-12')
        self.assertEqual(self.task['status'], 'needs_spec')
        self.assertIn('Keep this exact wording.', self.task['description'])
        self.assertEqual(self.task['source']['intake_key'], 'github:keving3ng/workbench-intake#64')
        self.assertEqual(self.task['source']['advisory_hints'], {'work_type': 'planned', 'priority_hint': '1'})
        self.assertEqual(self.github.issue['state'], 'CLOSED')
        self.assertTrue(any(call[0] == 'comment' and 'Workbench intake receipt' in call[2]
                            for call in self.github.calls))

    def test_retry_reconciles_receipt_to_same_task_without_creating_duplicate(self) -> None:
        first = process_intake({'operation': 'import', 'issue_number': 64, 'project_id': 'app'},
                               self.request, self.github)
        self.github.issue['state'] = 'OPEN'
        self.github.issue['labels'] = [{'name': 'intake'}]
        second = process_intake({'operation': 'import', 'issue_number': 64}, self.request, self.github)
        self.assertEqual(first['task_id'], second['task_id'])
        self.assertEqual(second['status'], 'filed')
        self.assertEqual(len(self.tasks), 1)
        self.github = FakeGitHub(idea())
        self.task['source'], self.task['events'] = {}, []

        def request(method: str, path: str, sent: dict | None = None) -> dict:
            if path.endswith('/comments'):
                self.task['events'].append({'kind': 'comment', 'body': sent['do']})
                return {}
            return self.request(method, path, sent)

        reuse = {'operation': 'import', 'issue_number': 64, 'project_id': 'app', 'duplicate_task_id': 'APP-12'}
        failing = patch.object(self.github, 'close', side_effect=IntakeError('GitHub did not close the issue.'))
        with failing, self.assertRaisesRegex(IntakeError, 'did not close'):
            process_intake(reuse, request, self.github)
        self.assertEqual(process_intake(reuse, request, self.github)['status'], 'filed', 'BENCH-379')

    def test_secret_is_not_echoed_or_filed(self) -> None:
        secret = 'ghp_' + 'A' * 32
        self.github.issue['body'] = '## Original request\n\n' + secret
        result = process_intake({'operation': 'import', 'issue_number': 64, 'project_id': 'app'},
                                self.request, self.github)
        self.assertEqual(result['status'], 'secret_detected')
        self.assertNotIn(secret, str(result))
        self.assertIsNone(self.task)
        self.assertFalse(any(call[0] == 'comment' for call in self.github.calls))

    def test_bench_111_import_without_workbench_url_fails_before_creating_a_task(self) -> None:
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(IntakeError):
            process_intake({'operation': 'import', 'issue_number': 64, 'project_id': 'app'}, self.request, self.github)
        self.assertIsNone(self.task)

    def test_issue_number_is_bounded_and_no_github_call_occurs(self) -> None:
        with self.assertRaises(IntakeError):
            process_intake({'operation': 'inspect', 'issue_number': True}, self.request, self.github)
        self.assertEqual(self.github.calls, [])

    def test_parser_preserves_verbatim_request_and_rejects_invalid_hint(self) -> None:
        issue = idea(
            body=(
                '## Original request\n\n  Keep this\nwording.  \n\n## Context and supporting links\n\n- priority_hint: '
                '5'
            )
        )
        parsed = parse_issue(issue)
        self.assertEqual(parsed['original_request'], '  Keep this\nwording.  ')
        self.assertEqual(parsed['validation_failures'], ['hint:priority_hint'])

    def test_receipt_has_structured_utc_timestamp_and_parses_strictly(self) -> None:
        task = {'id': 'APP-12', 'project_id': 'app'}
        comment = _receipt_comment(task, 'created', 'github:keving3ng/workbench-intake#64')
        parsed = parse_issue(dict(idea(), comments=[{'body': comment}]))
        state, receipt = _read_receipt(parsed)
        self.assertEqual(state, 'valid')
        self.assertEqual(receipt['task_id'], 'APP-12')
        self.assertTrue(receipt['filed_at'].endswith('Z'))
        malformed = parse_issue(dict(idea(), comments=[{'body': comment.replace('filed_at:', 'filed:') }]))
        self.assertEqual(_read_receipt(malformed)[0], 'invalid')

    def test_mcp_exposes_manual_tool_and_routes_through_the_mockable_workflow(self) -> None:
        definition = next(tool for tool in mcp.TOOLS if tool['name'] == 'process_intake')
        self.assertEqual(definition['inputSchema']['required'], ['operation'])
        self.assertTrue(definition['annotations']['openWorldHint'])
        self.assertFalse(definition['annotations']['readOnlyHint'])
        args = {'operation': 'inspect', 'issue_number': 64}
        with patch('workbench.mcp.process_intake', return_value={'status': 'ok'}) as process, \
                patch('workbench.mcp.GitHubCLI') as github:
            self.assertEqual(mcp.call('process_intake', args), {'status': 'ok'})
        process.assert_called_once()
        self.assertEqual(process.call_args.args[0], args)
        github.assert_called_once_with()
