"""Audit history must stay ordered, factual, and free of claim secrets."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from workbench.store import Problem, Store
from workbench import mcp
import test_http


class Audit(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'audit.db')
        self.store.save_project({'id':'app','name':'App'},'human')
        self.task=self.store.create_task({'project_id':'app','title':'Feature','status':'ready'},'human')

    def tearDown(self):self.directory.cleanup()

    def test_explicit_dispatch_completion_and_redaction(self):
        dispatch=self.store.record_dispatch(self.task['id'],{'machine':'MBP','coordinator':'code','model':'gpt-6.1-sol','effort':'medium','claim_token':'private'},'coordinator')
        claim=self.store.claim({},'worker',self.task['id'])
        with self.store.transaction() as db:
            db.execute("UPDATE events SET created_at=created_at-1320 WHERE task_id=? AND kind='claim'",(self.task['id'],))
        self.store.update_task(self.task['id'],{'version':claim['version'],'status':'done','result':'[PR](https://example.com/pr)'},'worker',claim['claim_token'])
        items=self.store.audit({})['items']
        self.assertAlmostEqual(items[0]['elapsed_seconds'],1320,delta=2)
        self.assertEqual(items[-2]['id'],dispatch['id'])
        self.assertEqual(items[-2]['metadata']['machine'],'MBP')
        self.assertNotIn(claim['claim_token'],json.dumps(items))
        self.assertNotIn('private',json.dumps(items))
        self.assertNotIn('model',items[1]['metadata'])
        with self.assertRaises(Problem):
            self.store.record_dispatch(self.task['id'],{'machine':'MBP','coordinator':'code','model':'model','effort':'high'},'coordinator')

    def test_historical_unknown_duration_and_stable_pagination(self):
        self.store.update_task(self.task['id'],{'version':1,'status':'done','result':'Historical completion'},'human','')
        first=self.store.audit({'limit':1})
        self.assertIsNone(first['items'][0]['elapsed_seconds'])
        self.store.create_task({'project_id':'app','title':'New event'},'human')
        second=self.store.audit({'limit':1,'before':first['next_before']})
        self.assertLess(second['items'][0]['id'],first['items'][0]['id'])
        self.assertIsNone(second['next_before'])
        self.assertEqual(self.store.audit({'project_id':'other'})['items'],[])
        with self.assertRaises(Problem):self.store.audit({'before':'invalid'})

    def test_http_and_mcp_routing(self):
        client=test_http.HTTP();client.server=type('Server',(),{'store':self.store})()
        status,_,event=client.call('POST','/api/tasks/'+self.task['id']+'/dispatches',{'machine':'MBP','coordinator':'code','model':'gpt-6.1-sol','effort':'medium'})
        self.assertEqual(status,201)
        self.assertEqual(client.call('GET','/api/audit?limit=1')[2]['items'][0]['id'],event['id'])
        self.assertEqual(client.call('GET','/api/audit?before=bad')[0],400)
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('record_dispatch',{'id':self.task['id'],'machine':'MBP','coordinator':'code','model':'gpt-6.1-sol','effort':'medium'})
            self.assertEqual(request.call_args.args[1],'/api/tasks/'+self.task['id']+'/dispatches')
            mcp.call('audit',{'limit':50})
            self.assertEqual(request.call_args.args[1],'/api/audit?limit=50')
