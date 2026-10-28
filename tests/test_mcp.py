import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from workbench import mcp

class MCP(unittest.TestCase):
    def messages(self,requests):
        output=io.StringIO()
        with patch('sys.stdin',io.StringIO('\n'.join(json.dumps(r) for r in requests))),redirect_stdout(output):
            mcp.main()
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_initialize_discover_and_call(self):
        with patch('workbench.mcp.request',return_value={'items':[]}) as request:
            replies=self.messages([
                {'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}},
                {'jsonrpc':'2.0','method':'notifications/initialized'},
                {'jsonrpc':'2.0','id':2,'method':'tools/list'},
                {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'tasks','arguments':{'project_id':'app','q':'offline cache'}}},
            ])
        self.assertEqual(replies[0]['result']['protocolVersion'],'2025-11-25')
        self.assertTrue(any(t['name']=='claim' for t in replies[1]['result']['tools']))
        self.assertFalse(replies[2]['result']['isError'])
        request.assert_called_once_with('GET','/api/tasks?project_id=app&q=offline+cache')

    def test_claim_and_update_map_to_fenced_api(self):
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('claim',{'project_id':'app'})
            request.assert_called_with('POST','/api/claim-next',{'project_id':'app'})
            mcp.call('update_task',{'id':'APP-1','version':2,'status':'review','claim_token':'private'})
            request.assert_called_with('PATCH','/api/tasks/APP-1',{'version':2,'status':'review'},'private')
            mcp.call('update_task',{'id':'APP-1','version':3,'status':'cancelled','cancellation':{'resolution':'wont_do','reason':'Out of scope'}})
            request.assert_called_with('PATCH','/api/tasks/APP-1',{'version':3,'status':'cancelled','cancellation':{'resolution':'wont_do','reason':'Out of scope'}},None)

    def test_project_context_can_request_only_needed_sections(self):
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('project_context',{'id':'app','sections':['project','memories']})
            request.assert_called_with('GET','/api/projects/app/context?sections=project%2Cmemories')

    def test_document_tools_preserve_review_revision_and_claim_token(self):
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('save_document',{'task_id':'APP-1','title':'Proposal','content':'Options','claim_token':'private'})
            request.assert_called_with('POST','/api/documents',{'task_id':'APP-1','title':'Proposal','content':'Options'},'private')
            mcp.call('submit_document',{'id':'DOC-ABC','version':2,'revision':1,'claim_token':'private'})
            request.assert_called_with('POST','/api/documents/DOC-ABC/reviews',{'version':2,'revision':1,'action':'submit'},'private')
        self.assertFalse(any(t['name'] in ('approve_document','reject_document') for t in mcp.TOOLS))

    def test_uninitialized_calls_are_rejected(self):
        reply=self.messages([{'jsonrpc':'2.0','id':1,'method':'tools/list'}])[0]
        self.assertIn('error',reply)

if __name__=='__main__':unittest.main()
