import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import ANY, call, patch

from scripts.mcp_schema_snapshot import live_surface, load_snapshot, surface_problem
from workbench import mcp
from workbench.client import request as client_request
from workbench.schema_version import MCP_SCHEMA_VERSION
from workbench.tool_arguments import ServerSchemaProbe

COMPLEX = {'project_id': 'app', 'title': 'Task with complexity', 'complexity': 6}
NIGHTLY = {'project_id': 'app', 'title': 'Nightly', 'priority': 1, 'recurrence': {'kind': 'daily', 'time': '02:00'}}
FINISH = {'id': 'APP-1', 'version': 2, 'claim_token': 'secret-token', 'result': 'Tested', 'complexity': 3}
NEXT = {'complete_current': FINISH, 'project_id': 'app', 'lease_seconds': 3600}
BATCH = {'project_id': 'app', 'idempotency_key': 'batch-1', 'tasks': [
    {'ref_id': 'root', 'title': 'Root task'}, {'title': 'Child task', 'parent_id': 'root', 'depends_on': ['#0']}]}
PROPOSAL = {'task_id': 'APP-1', 'title': 'Proposal', 'content': 'Options'}
REVIEW = {'version': 2, 'revision': 1, 'decision': {'actions': ['approve']}}
QUEUE = '/api/tasks/ready-queue?'
CANCEL = {'version': 3, 'status': 'cancelled', 'cancellation': {'resolution': 'wont_do', 'reason': 'Out of scope'}}
DISPATCH = (
    ('claim', {'project_id': 'app'}, ('POST', '/api/claim-next', {'project_id': 'app', 'view': 'brief'})),
    ('update_task', {'id': 'APP-1', 'version': 2, 'status': 'review', 'claim_token': 'private'},
     ('PATCH', '/api/tasks/APP-1', {'version': 2, 'status': 'review'}, 'private')),
    ('update_task', {'id': 'APP-1', **CANCEL}, ('PATCH', '/api/tasks/APP-1', CANCEL, None)),
    ('interrupted_tasks', {'project_id': 'app', 'limit': 25},
     ('GET', '/api/tasks/interrupted?project_id=app&limit=25&compact=true')),
    ('checkpoint', {'id': 'APP-1', 'claim_token': 'private', 'step': 'Resume here'},
     ('POST', '/api/tasks/APP-1/checkpoint', {'step': 'Resume here'}, 'private')),
    ('create_task', COMPLEX, ('POST', '/api/tasks', COMPLEX)),
    ('update_task', {'id': 'APP-1', 'version': 2, 'complexity': 8, 'claim_token': 'private'},
     ('PATCH', '/api/tasks/APP-1', {'version': 2, 'complexity': 8}, 'private')),
    ('project_context', {'id': 'app', 'sections': ['project', 'memories']},
     ('GET', '/api/projects/app/context?sections=project%2Cmemories')),
    ('save_document', {**PROPOSAL, 'claim_token': 'private'}, ('POST', '/api/documents', PROPOSAL, 'private')),
    ('submit_document', {'id': 'DOC-ABC', **REVIEW, 'claim_token': 'private'},
     ('POST', '/api/documents/DOC-ABC/reviews', {**REVIEW, 'action': 'submit'}, 'private')),
    ('save_milestone', {'title': 'Model factory'}, ('POST', '/api/milestones', {'title': 'Model factory'})),
    ('milestones', {'scope': 'workspace'}, ('GET', '/api/milestones?scope=workspace&limit=10&compact=true')),
    ('next_task', {'project_id': 'app'}, ('POST', '/api/tasks/next', {'project_id': 'app', 'view': 'brief'})),
    ('next_task', NEXT, ('POST', '/api/tasks/next', {**NEXT, 'view': 'brief'})),
    ('schedules', {'project_id': 'app', 'enabled': True},
     ('GET', '/api/schedules?project_id=app&enabled=true&limit=10&compact=true')),
    ('schedules', {'id': 'APP-S1'}, ('GET', '/api/schedules/APP-S1')),
    ('create_schedule', NIGHTLY, ('POST', '/api/schedules', NIGHTLY)),
    ('update_schedule', {'id': 'APP-S1', 'version': 1, 'enabled': False},
     ('PATCH', '/api/schedules/APP-S1', {'version': 1, 'enabled': False})),
    ('update_schedule', {'id': 'APP-S1', 'trigger': True}, ('POST', '/api/schedules/APP-S1/trigger', {})),
    ('search_content', {'q': 'starvation', 'project_id': 'app', 'kind': 'comments'},
     ('GET', '/api/search?q=starvation&project_id=app&kind=comments&limit=10&compact=true')),
    ('search_content', {'q': 'busy_timeout', 'kind': ['documents', 'comments'], 'limit': 10},
     ('GET', '/api/search?q=busy_timeout&kind=documents%2Ccomments&limit=10&compact=true')),
    ('batch_create_tasks', BATCH, ('POST', '/api/tasks/batch', BATCH)),
    ('batch_create_tasks', {**BATCH, 'claim_token': 'secret'}, ('POST', '/api/tasks/batch', BATCH, 'secret')),
    ('diff_document', {'id': 'DOC-1'}, ('GET', '/api/documents/DOC-1/diff')),
    ('diff_document', {'id': 'DOC-1', 'from_revision': 1, 'to_revision': 3},
     ('GET', '/api/documents/DOC-1/diff?from_revision=1&to_revision=3')),
    ('ready_queue', {'project_id': 'app', 'work_type': 'planned', 'limit': 5},
     ('GET', QUEUE + 'project_id=app&work_type=planned&limit=5&compact=true')),
    ('ready_queue', {}, ('GET', QUEUE + 'limit=10&compact=true')),
)


class MCP(unittest.TestCase):
    def messages(self, requests: list[dict]) -> list[dict]:
        output=io.StringIO()
        current=ServerSchemaProbe(lambda:{'mcp_schema_version':MCP_SCHEMA_VERSION})
        stdin=patch('sys.stdin',io.StringIO('\n'.join(json.dumps(r) for r in requests)))
        cache=patch.dict(os.environ,{'WORKBENCH_CLAIM_CACHE':'/nonexistent/claims.json'})
        with cache,stdin,redirect_stdout(output),patch('workbench.mcp.SCHEMA_PROBE',current):
            mcp.main()
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_initialize_discover_and_call(self) -> None:
        def reply(method: str, path: str, *rest: object, **options: object) -> object:
            if 'APP-404' in path:
                raise RuntimeError('Task not found')
            return {'items': []}
        calls = [('tasks', {'project_id': 'app', 'q': 'offline cache'}), ('tasks', {'bogus': 1}),
                 ('task', {'id': 'APP-404'})]
        with patch('workbench.mcp.request', side_effect=reply) as request:
            replies = self.messages([
                {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
                *({'jsonrpc': '2.0', 'id': 3 + n, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}
                  for n, (name, args) in enumerate(calls)),
            ])
        self.assertEqual(replies[0]['result']['protocolVersion'],'2025-11-25')
        self.assertTrue(any(t['name']=='claim' for t in replies[1]['result']['tools']))
        self.assertFalse(replies[2]['result']['isError'])
        listed = call('GET', '/api/tasks?project_id=app&q=offline+cache&limit=10&compact=true')
        self.assertEqual(request.call_args_list[0], listed)
        outcomes = [c.args[2] for c in request.call_args_list if c.args[1] == '/api/mcp/calls']
        self.assertEqual([(o['tool'], o['outcome']) for o in outcomes],
                         [('tasks', 'ok'), ('tasks', 'refused'), ('task', 'error')])

    def test_tools_map_to_api_requests(self) -> None:
        with patch('workbench.mcp.request', return_value={}) as request:
            for tool, arguments, expected in DISPATCH:
                with self.subTest(tool=tool, arguments=arguments):
                    mcp.call(tool, arguments)
                    request.assert_called_with(*expected)
        tools = {t['name']: t for t in mcp.TOOLS}
        self.assertFalse({'approve_document', 'reject_document'} & set(tools))
        reads = ('interrupted_tasks', 'schedules', 'search_content', 'diff_document', 'ready_queue')
        self.assertTrue(all(tools[name]['annotations']['readOnlyHint'] for name in reads))
        self.assertFalse(tools['batch_create_tasks']['annotations']['readOnlyHint'])
        for name in ('create_task', 'tasks'):
            bounds = tools[name]['inputSchema']['properties']['complexity']
            self.assertEqual((bounds['minimum'], bounds['maximum']), (1, 10))

    def test_agent_loop_is_discoverable_read_only_and_returns_repo_guidance(self) -> None:
        with patch('workbench.mcp.request') as request:
            replies=self.messages([
                {'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}},
                {'jsonrpc':'2.0','method':'notifications/initialized'},
                {'jsonrpc':'2.0','id':2,'method':'tools/list'},
                {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'agent_loop','arguments':{}}},
            ])
        definition=next(t for t in replies[1]['result']['tools'] if t['name']=='agent_loop')
        self.assertTrue(definition['annotations']['readOnlyHint'])
        self.assertEqual(definition['inputSchema']['properties'],{})
        self.assertFalse(replies[2]['result']['isError'])
        text=replies[2]['result']['content'][0]['text']
        self.assertEqual(text,mcp.AGENT_LOOP_PATH.read_text(encoding='utf-8'))
        for expected in ('claim','heartbeat','structured blocker','medium','top 5%','live'):
            self.assertIn(expected,text)
        request.assert_called_once_with('POST', '/api/mcp/calls', ANY, timeout=2)

    def test_agent_loop_reports_missing_or_oversized_guidance(self) -> None:
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temp:
            path=Path(temp)/'agent-loop.md'
            with patch.object(mcp,'AGENT_LOOP_PATH',path):
                with self.assertRaises(FileNotFoundError):
                    mcp.call('agent_loop', {})
                path.write_bytes(b'x'*(mcp.AGENT_LOOP_MAX_BYTES+1))
                with self.assertRaisesRegex(ValueError, 'size limit'):
                    mcp.call('agent_loop', {})

    def test_uninitialized_calls_are_rejected(self) -> None:
        reply=self.messages([{'jsonrpc':'2.0','id':1,'method':'tools/list'}])[0]
        self.assertIn('error',reply)

    def test_client_request_without_credentials_preserves_agent_and_claim_headers(self) -> None:
        with (
            patch.dict(os.environ, {'WORKBENCH_URL': 'http://localhost:8402', 'WORKBENCH_AGENT': 'worker'}, clear=True),
            patch('workbench.client.open_api', return_value=io.BytesIO(b'{"ok":true}')) as call,
        ):
            self.assertEqual(client_request('POST', '/api/tasks/APP-1/heartbeat', {}, 'claim-secret'), {'ok': True})
        headers = {k.lower(): v for k, v in call.call_args.args[0].header_items()}
        self.assertEqual(headers['x-agent'], 'worker')
        self.assertEqual(headers['x-claim-token'], 'claim-secret')
        self.assertNotIn('authorization', headers)

    def test_bench_101_tool_surface_matches_snapshot_for_schema_version(self) -> None:
        problem=surface_problem(load_snapshot(),live_surface(),MCP_SCHEMA_VERSION)
        if problem:
            self.fail(problem)

if __name__ == '__main__':
    unittest.main()
