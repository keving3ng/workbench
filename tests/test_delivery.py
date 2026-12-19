import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_http

from workbench import mcp
from workbench.store import Problem, Store

DECISION = {'review': {'review_reason': 'decision', 'reason': 'Ship it?'}}


class Delivery(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'delivery.db')
        self.store.save_project({'id':'app','name':'App','repo_url':'https://github.com/acme/app'},'human')
        self.task=self.store.create_task({'project_id':'app','title':'Ship feature','status':'ready'},'human')
        self.receipt={'commit_sha':'abc123','branch':'main','worktree':'/tmp/app','keg_job_id':'job-1',
                      'release_id':'release-1','live_url':'https://app.example','health_status':'healthy',
                      'summary':'Deployed the feature','evidence':'/readyz returned 200'}

    def tearDown(self) -> None: self.directory.cleanup()

    def test_claim_fencing_atomic_audit_and_task_attachment(self) -> None:
        with self.assertRaises(Problem):
            self.store.record_delivery(self.task['id'],self.receipt,'worker','wrong')
        claim=self.store.claim({},'worker',self.task['id'])
        with self.assertRaises(Problem):
            self.store.record_delivery(self.task['id'],self.receipt,'other',claim['claim_token'])
        event=self.store.record_delivery(self.task['id'],self.receipt,'worker',claim['claim_token'])
        detail=self.store.detail(self.task['id'])
        self.assertEqual(detail['delivery_receipt'],{**self.receipt,'default_branch':True,'non_default_branch_reason':None})
        self.assertEqual(event['kind'],'task_delivered')
        audit=self.store.audit({'event_type':'delivery','project_id':'app'})['items']
        self.assertEqual(len(audit),1)
        self.assertEqual(audit[0]['metadata']['commit_sha'],'abc123')
        self.assertNotIn(claim['claim_token'],json.dumps(detail)+json.dumps(audit))

    def test_validation_and_human_receipt(self) -> None:
        invalid={**self.receipt,'live_url':'file:///etc/passwd'}
        with self.assertRaises(Problem):
            self.store.record_delivery(self.task['id'], invalid, 'human', human=True)
        invalid={**self.receipt,'health_status':'green'}
        with self.assertRaises(Problem):
            self.store.record_delivery(self.task['id'], invalid, 'human', human=True)
        self.assertEqual(self.store.audit({'event_type':'delivery'})['items'],[])
        event=self.store.record_delivery(self.task['id'],self.receipt,'human',human=True)
        self.assertEqual(event['metadata']['release_id'],'release-1')

    def test_bench_193_schema_publishes_required_fields_and_errors_name_all_missing(self) -> None:
        tool=next(t for t in mcp.TOOLS if t['name']=='record_delivery')
        for name in ('commit_sha','branch','health_status','healthy','unhealthy','unknown'):
            self.assertIn(name,tool['description'])
        self.assertEqual(tool['inputSchema']['required'],['id','commit_sha','branch','health_status'])
        client = test_http.HTTP()
        client.server = type('Server', (), {'store': self.store})()
        claim=self.store.claim({},'agent-one',self.task['id'])
        status,_,body=client.call('POST','/api/tasks/'+self.task['id']+'/delivery',{'summary':'shipped'},
                                  extra={'X-Claim-Token':claim['claim_token']})
        self.assertEqual(status,400)
        for name in ('commit_sha','branch','health_status'):
            self.assertIn(name,body['error'])

    def test_http_route_and_mcp_tool_contract(self) -> None:
        client = test_http.HTTP()
        client.server = type('Server', (), {'store': self.store})()
        claim=self.store.claim({},'agent-one',self.task['id'])
        status,_,event=client.call('POST','/api/tasks/'+self.task['id']+'/delivery',self.receipt,
                                   extra={'X-Claim-Token':claim['claim_token']})
        self.assertEqual(status,201)
        self.assertEqual(event['kind'],'task_delivered')
        status,_,detail=client.call('GET','/api/tasks/'+self.task['id'],auth=False)
        self.assertEqual(status,200)
        self.assertEqual(detail['delivery_receipt']['release_id'],'release-1')
        schema=next(t['inputSchema'] for t in mcp.TOOLS if t['name']=='record_delivery')
        self.assertEqual(schema['properties']['health_status']['enum'],['healthy','unhealthy','unknown'])
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('record_delivery',{'id':self.task['id'],'claim_token':'claim-secret',**self.receipt})
            request.assert_called_once_with('POST','/api/tasks/'+self.task['id']+'/delivery',self.receipt,'claim-secret')

    def test_task_list_and_audit_expose_safe_receipt_fields(self) -> None:
        self.store.record_delivery(self.task['id'],self.receipt,'human',human=True)
        listed=self.store.listing({'project_id':'app'})[0]
        self.assertEqual(listed['delivery_receipt']['health_status'],'healthy')
        event=self.store.audit({'event_type':'delivery'})['items'][0]
        self.assertEqual(event['metadata']['release_id'],'release-1')
        self.assertNotIn('evidence',event['metadata'])

    def test_bench_140_last_holder_amends_delivery_after_the_claim_ended(self) -> None:
        unknown={**self.receipt,'health_status':'unknown'}
        for status in ('done','review'):
            with self.subTest(status=status):
                task=self.store.create_task({'project_id':'app','title':'Ship '+status,'status':'ready'},'human')
                claim=self.store.claim({},'worker',task['id'])
                first=self.store.record_delivery(task['id'],unknown,'worker',claim['claim_token'])
                finished={'version':claim['version'],'status':status,'result':'Shipped',**DECISION.get(status,{})}
                self.store.update_task(task['id'],finished,'worker',claim['claim_token'])
                with self.assertRaises(Problem) as refused:
                    self.store.record_delivery(task['id'],self.receipt,'other')
                self.assertEqual(refused.exception.status,409)
                amended=self.store.record_delivery(task['id'],self.receipt,'worker')
                self.assertEqual(amended['metadata']['amends_event_id'],first['id'])
                self.assertEqual(self.store.detail(task['id'])['delivery_receipt']['health_status'],'healthy')
                events=[e for e in self.store.events(0,'app') if e['task_id']==task['id']]
                history=[json.loads(e['body'])['health_status'] for e in events if e['kind']=='task_delivered']
                self.assertEqual(history,['unknown','healthy'])

    def test_bench_140_transferred_claim_makes_only_the_new_owner_the_last_holder(self) -> None:
        for status in ('done','review'):
            with self.subTest(status=status):
                task=self.store.create_task({'project_id':'app','title':'Move '+status,'status':'ready'},'human')
                first=self.store.claim({},'agent-a',task['id'])
                moved=self.store.claim({'to_owner':'agent-b'},'agent-a',task['id'],first['claim_token'],'transfer')
                finished={'version':moved['version'],'status':status,'result':'Shipped',**DECISION.get(status,{})}
                self.store.update_task(task['id'],finished,'agent-b',moved['claim_token'])
                with self.assertRaises(Problem) as refused:
                    self.store.record_delivery(task['id'],self.receipt,'agent-a')
                self.assertEqual(refused.exception.status,409)
                event=self.store.record_delivery(task['id'],self.receipt,'agent-b')
                self.assertEqual(event['actor'],'agent-b')


if __name__ == '__main__':
    unittest.main()
