import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import call, patch

from scripts.mcp_schema_snapshot import live_surface, load_snapshot, surface_problem
from workbench import mcp
from workbench.client import request as client_request
from workbench.schema_version import MCP_SCHEMA_VERSION
from workbench.tool_arguments import ServerSchemaProbe


class MCP(unittest.TestCase):
    def messages(self, requests: list[dict]) -> list[dict]:
        output=io.StringIO()
        current=ServerSchemaProbe(lambda:{'mcp_schema_version':MCP_SCHEMA_VERSION})
        stdin=patch('sys.stdin',io.StringIO('\n'.join(json.dumps(r) for r in requests)))
        with stdin,redirect_stdout(output),patch('workbench.mcp.SCHEMA_PROBE',current):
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

    def test_claim_and_update_map_to_fenced_api(self) -> None:
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('claim',{'project_id':'app'})
            request.assert_called_with('POST','/api/claim-next',{'project_id':'app'})
            mcp.call('update_task',{'id':'APP-1','version':2,'status':'review','claim_token':'private'})
            request.assert_called_with('PATCH','/api/tasks/APP-1',{'version':2,'status':'review'},'private')
            mcp.call(
                'update_task',
                {
                    'id': 'APP-1',
                    'version': 3,
                    'status': 'cancelled',
                    'cancellation': {'resolution': 'wont_do', 'reason': 'Out of scope'},
                },
            )
            request.assert_called_with(
                'PATCH',
                '/api/tasks/APP-1',
                {
                    'version': 3,
                    'status': 'cancelled',
                    'cancellation': {'resolution': 'wont_do', 'reason': 'Out of scope'},
                },
                None,
            )

    def test_interrupted_and_checkpoint_tools_map_to_api(self) -> None:
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('interrupted_tasks',{'project_id':'app','limit':25})
            request.assert_called_with('GET','/api/tasks/interrupted?project_id=app&limit=25&compact=true')
            mcp.call('checkpoint',{'id':'APP-1','claim_token':'private','step':'Resume here'})
            request.assert_called_with('POST','/api/tasks/APP-1/checkpoint',{'step':'Resume here'},'private')
        names={t['name']:t for t in mcp.TOOLS}
        self.assertTrue(names['interrupted_tasks']['annotations']['readOnlyHint'])

    def test_complexity_in_mcp_tools(self) -> None:
        create_schema = next(t['inputSchema'] for t in mcp.TOOLS if t['name'] == 'create_task')
        self.assertEqual(create_schema['properties']['complexity']['minimum'], 1)
        self.assertEqual(create_schema['properties']['complexity']['maximum'], 10)
        tasks_schema = next(t['inputSchema'] for t in mcp.TOOLS if t['name'] == 'tasks')
        self.assertEqual(tasks_schema['properties']['complexity']['minimum'], 1)
        self.assertEqual(tasks_schema['properties']['complexity']['maximum'], 10)

        with patch('workbench.mcp.request', return_value={}) as request:
            mcp.call('create_task', {'project_id': 'app', 'title': 'Task with complexity', 'complexity': 6})
            request.assert_called_with(
                'POST', '/api/tasks', {'project_id': 'app', 'title': 'Task with complexity', 'complexity': 6}
            )

            mcp.call('update_task', {'id': 'APP-1', 'version': 2, 'complexity': 8, 'claim_token': 'private'})
            request.assert_called_with('PATCH', '/api/tasks/APP-1', {'version': 2, 'complexity': 8}, 'private')

    def test_project_context_can_request_only_needed_sections(self) -> None:
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('project_context',{'id':'app','sections':['project','memories']})
            request.assert_called_with('GET','/api/projects/app/context?sections=project%2Cmemories')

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
        request.assert_called_once_with('POST', '/api/mcp/calls', {'tool': 'agent_loop', 'outcome': 'ok'}, timeout=2)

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

    def test_document_tools_preserve_review_revision_and_claim_token(self) -> None:
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('save_document',{'task_id':'APP-1','title':'Proposal','content':'Options','claim_token':'private'})
            request.assert_called_with('POST','/api/documents',{'task_id':'APP-1','title':'Proposal','content':'Options'},'private')
            mcp.call('submit_document',{'id':'DOC-ABC','version':2,'revision':1,'claim_token':'private','decision':{'actions':['approve']}})
            request.assert_called_with('POST','/api/documents/DOC-ABC/reviews',{'version':2,'revision':1,'decision':{'actions':['approve']},'action':'submit'},'private')
        self.assertFalse(any(t['name'] in ('approve_document','reject_document') for t in mcp.TOOLS))

    def test_milestone_tools_allow_workspace_initiatives(self) -> None:
        save_schema = next(t['inputSchema'] for t in mcp.TOOLS if t['name'] == 'save_milestone')
        self.assertEqual(save_schema['required'], ['title'])
        list_schema = next(t['inputSchema'] for t in mcp.TOOLS if t['name'] == 'milestones')
        self.assertEqual(list_schema['properties']['scope']['enum'], ['project', 'workspace'])
        with patch('workbench.mcp.request', return_value={}) as request:
            mcp.call('save_milestone', {'title': 'Model factory'})
            request.assert_called_with('POST', '/api/milestones', {'title': 'Model factory'})
            mcp.call('milestones', {'scope': 'workspace'})
            request.assert_called_with('GET', '/api/milestones?scope=workspace&limit=10&compact=true')

    def test_next_task_tool_definition_and_dispatch(self) -> None:
        next_schema = next(t['inputSchema'] for t in mcp.TOOLS if t['name'] == 'next_task')
        self.assertIn('complete_current', next_schema['properties'])
        self.assertIn('project_id', next_schema['properties'])
        self.assertIn('milestone_id', next_schema['properties'])
        self.assertIn('lease_seconds', next_schema['properties'])

        with patch('workbench.mcp.request', return_value={'completed_task': None, 'next_task': None}) as request:
            mcp.call('next_task', {'project_id': 'app'})
            request.assert_called_with('POST', '/api/tasks/next', {'project_id': 'app'})

            payload = {
                'complete_current': {
                    'id': 'APP-1',
                    'version': 2,
                    'claim_token': 'secret-token',
                    'result': 'Implemented and tested',
                    'complexity': 3
                },
                'project_id': 'app',
                'lease_seconds': 3600
            }
            mcp.call('next_task', payload)
            request.assert_called_with('POST', '/api/tasks/next', payload)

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

    def test_schedule_mcp_tools_definitions_and_dispatch(self) -> None:
        names = {t['name']: t for t in mcp.TOOLS}
        self.assertIn('schedules', names)
        self.assertIn('create_schedule', names)
        self.assertIn('update_schedule', names)
        self.assertTrue(names['schedules']['annotations']['readOnlyHint'])

        with patch('workbench.mcp.request', return_value={}) as request:
            mcp.call('schedules', {'project_id': 'app', 'enabled': True})
            request.assert_called_with('GET', '/api/schedules?project_id=app&enabled=true&limit=10&compact=true')

            mcp.call('schedules', {'id': 'APP-S1'})
            request.assert_called_with('GET', '/api/schedules/APP-S1')

            mcp.call('create_schedule', {
                'project_id': 'app',
                'title': 'Nightly smoke',
                'priority': 1,
                'recurrence': {'kind': 'daily', 'time': '02:00'},
            })
            request.assert_called_with('POST', '/api/schedules', {
                'project_id': 'app',
                'title': 'Nightly smoke',
                'priority': 1,
                'recurrence': {'kind': 'daily', 'time': '02:00'},
            })

            mcp.call('update_schedule', {
                'id': 'APP-S1',
                'version': 1,
                'enabled': False,
            })
            request.assert_called_with('PATCH', '/api/schedules/APP-S1', {'version': 1, 'enabled': False})

            mcp.call('update_schedule', {
                'id': 'APP-S1',
                'trigger': True,
            })
            request.assert_called_with('POST', '/api/schedules/APP-S1/trigger', {})

    def test_search_content_mcp_tool_definition_and_dispatch(self) -> None:
        names = {t['name']: t for t in mcp.TOOLS}
        self.assertIn('search_content', names)
        self.assertTrue(names['search_content']['annotations']['readOnlyHint'])

        with patch('workbench.mcp.request', return_value={'items': []}) as request:
            mcp.call('search_content', {'q': 'starvation', 'project_id': 'app', 'kind': 'comments'})
            request.assert_called_with(
                'GET', '/api/search?q=starvation&project_id=app&kind=comments&limit=10&compact=true')

            mcp.call('search_content', {'q': 'busy_timeout', 'kind': ['documents', 'comments'], 'limit': 10})
            request.assert_called_with(
                'GET', '/api/search?q=busy_timeout&kind=documents%2Ccomments&limit=10&compact=true')

    def test_batch_create_tasks_mcp_tool_definition_and_dispatch(self) -> None:
        names = {t['name']: t for t in mcp.TOOLS}
        self.assertIn('batch_create_tasks', names)
        self.assertFalse(names['batch_create_tasks']['annotations']['readOnlyHint'])

        payload = {
            'project_id': 'app',
            'idempotency_key': 'batch-1',
            'tasks': [
                {'ref_id': 'root', 'title': 'Root task'},
                {'title': 'Child task', 'parent_id': 'root', 'depends_on': ['#0']},
            ],
        }
        with patch('workbench.mcp.request', return_value={'items': [], 'count': 2}) as request:
            mcp.call('batch_create_tasks', payload)
            request.assert_called_with('POST', '/api/tasks/batch', payload)

            mcp.call('batch_create_tasks', {**payload, 'claim_token': 'secret'})
            request.assert_called_with('POST', '/api/tasks/batch', payload, 'secret')

    def test_diff_document_mcp_tool_definition_and_dispatch(self) -> None:
        names={t['name']:t for t in mcp.TOOLS}
        self.assertTrue(names['diff_document']['annotations']['readOnlyHint'])
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('diff_document',{'id':'DOC-1'})
            request.assert_called_with('GET','/api/documents/DOC-1/diff')
            mcp.call('diff_document',{'id':'DOC-1','from_revision':1,'to_revision':3})
            request.assert_called_with('GET','/api/documents/DOC-1/diff?from_revision=1&to_revision=3')

    def test_ready_queue_mcp_tool_definition_and_dispatch(self) -> None:
        names={t['name']:t for t in mcp.TOOLS}
        self.assertTrue(names['ready_queue']['annotations']['readOnlyHint'])
        with patch('workbench.mcp.request',return_value={'items':[]}) as request:
            mcp.call('ready_queue',{'project_id':'app','work_type':'planned','limit':5})
            request.assert_called_with('GET','/api/tasks/ready-queue?project_id=app&work_type=planned&limit=5&compact=true')
            mcp.call('ready_queue',{})
            request.assert_called_with('GET','/api/tasks/ready-queue?limit=10&compact=true')

    def test_bench_101_tool_surface_matches_snapshot_for_schema_version(self) -> None:
        problem=surface_problem(load_snapshot(),live_surface(),MCP_SCHEMA_VERSION)
        if problem:
            self.fail(problem)

if __name__ == '__main__':
    unittest.main()
