"""Audit history must stay ordered, factual, and free of claim secrets."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_http

from workbench import mcp
from workbench.store import Problem, Store


class Audit(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'audit.db')
        self.store.save_project({'id':'app','name':'App'},'human')
        self.task=self.store.create_task({'project_id':'app','title':'Feature','status':'ready'},'human')

    def tearDown(self) -> None:self.directory.cleanup()

    def test_explicit_dispatch_completion_and_redaction(self) -> None:
        dispatch=self.store.record_dispatch(self.task['id'],{'machine':'MBP','coordinator':'code','model':'gpt-6.1-sol','effort':'medium','claim_token':'private'},'coordinator')
        claim=self.store.claim({},'worker',self.task['id'])
        with self.store.transaction() as db:
            db.execute(
                "UPDATE events SET created_at=created_at-1320 WHERE task_id=? AND kind='claim'", (self.task['id'],)
            )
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

    def test_historical_unknown_duration_and_stable_pagination(self) -> None:
        self.store.update_task(
            self.task['id'], {'version': 1, 'status': 'done', 'result': 'Historical completion'}, 'human', ''
        )
        first=self.store.audit({'limit':1})
        self.assertIsNone(first['items'][0]['elapsed_seconds'])
        self.store.create_task({'project_id':'app','title':'New event'},'human')
        second=self.store.audit({'limit':1,'before':first['next_before']})
        self.assertLess(second['items'][0]['id'],first['items'][0]['id'])
        self.assertIsNone(second['next_before'])
        self.store.save_project({'id':'other','name':'Other'},'human')
        self.assertEqual(self.store.audit({'project_id':'other'})['items'],[])
        with self.assertRaises(Problem):
            self.store.audit({'before': 'invalid'})

    def test_filtered_http_and_mcp_contract(self) -> None:
        client = test_http.HTTP()
        client.server = type('Server', (), {'store': self.store})()
        status,_,event=client.call('POST','/api/tasks/'+self.task['id']+'/dispatches',{'machine':'MBP','coordinator':'code','model':'gpt-6.1-sol','effort':'medium'})
        self.assertEqual(status,201)
        self.assertEqual(client.call('GET','/api/audit?limit=1')[2]['items'][0]['id'],event['id'])
        self.assertEqual(client.call('GET','/api/audit?before=bad')[0],400)
        items=client.call('GET','/api/audit?event_type=created&project_id=app&limit=1')[2]['items']
        self.assertEqual([item['kind'] for item in items],['created'])
        self.assertEqual(client.call('GET','/api/audit?event_type=review')[2]['items'],[])
        self.assertEqual(client.call('GET','/api/audit?event_type=unknown')[0],400)
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('record_dispatch',{'id':self.task['id'],'machine':'MBP','coordinator':'code','model':'gpt-6.1-sol','effort':'medium'})
            self.assertEqual(request.call_args.args[1],'/api/tasks/'+self.task['id']+'/dispatches')
            mcp.call('audit',{'event_type':'review','project_id':'app','before':123,'limit':2})
            self.assertEqual(request.call_args.args[1],'/api/audit?event_type=review&project_id=app&before=123&limit=2')
        schema=next(tool for tool in mcp.TOOLS if tool['name']=='audit')['inputSchema']
        self.assertEqual(set(schema['properties']['event_type']['enum']),{'dispatch','activity','claim','release','created','status','completed','review','delivery','slate','schedule'})

    def test_event_type_filters_before_pagination_and_project_scope(self) -> None:
        self.store.save_project({'id':'other','name':'Other'},'human')
        other=self.store.create_task({'project_id':'other','title':'Other'},'human')
        with self.store.transaction() as db:
            for kind, body in [
                ('dispatch', {}),
                ('claim', {}),
                ('updated', {'title': 'not lifecycle'}),
                ('updated', {'status': 'review'}),
                ('updated', {'status': 'done'}),
                ('release', {}),
                ('review_decided', {'action': 'approve', 'to': 'done', 'feedback': 'private review feedback'}),
                ('document_approve', {}),
                ('document_reject', {}),
                ('document_request_changes', {}),
                ('comment', {}),
            ]:
                self.store.event(db,self.task['id'],'app',kind,'worker',json.dumps(body))
            self.store.event(db,other['id'],'other','updated','worker',json.dumps({'status':'done'}))
        expected={'dispatch':1,'claim':1,'release':1,'created':1,'status':3,'completed':2,'review':4}
        for event_type,count in expected.items():
            with self.subTest(event_type=event_type):
                items=self.store.audit({'event_type':event_type,'project_id':'app'})['items']
                self.assertEqual(len(items),count)
                self.assertTrue(all(item['project_id']=='app' for item in items))
                self.assertNotIn('private review feedback',json.dumps(items))
        first=self.store.audit({'event_type':'review','project_id':'app','limit':2})
        with self.store.transaction() as db:
            self.store.event(db,self.task['id'],'app','review_decided','human','{}')
        second=self.store.audit({'event_type':'review','project_id':'app','limit':2,'before':first['next_before']})
        ids=[item['id'] for item in first['items']+second['items']]
        self.assertEqual(len(ids),4)
        self.assertEqual(len(set(ids)),4)
        self.assertEqual(ids,sorted(ids,reverse=True))
        self.assertIsNone(second['next_before'])
        for value in ('unknown',"dispatch' OR 1=1 --",None,[]):
            with self.assertRaises(Problem):
                self.store.audit({'event_type': value})

    def test_record_slate_and_audit_filtering(self) -> None:
        t2 = self.store.create_task({'project_id':'app','title':'Second feature','complexity':4},'human')
        slate = self.store.record_slate({
            'task_ids': [self.task['id'], t2['id']],
            'total_complexity': 7,
            'time_budget_hours': 3.0,
            'rationale': 'Planned primary and secondary features for 3-hour period'
        }, 'worker-1')
        self.assertEqual(slate['kind'], 'slate')
        self.assertEqual(slate['actor'], 'worker-1')
        self.assertEqual(slate['metadata']['task_ids'], [self.task['id'], t2['id']])
        self.assertEqual(slate['metadata']['total_complexity'], 7)
        self.assertEqual(slate['metadata']['time_budget_hours'], 3.0)

        audit = self.store.audit({'event_type':'slate'})
        self.assertEqual(len(audit['items']), 1)
        item = audit['items'][0]
        self.assertEqual(item['kind'], 'slate')
        self.assertEqual(item['metadata']['task_ids'], [self.task['id'], t2['id']])
        self.assertEqual(item['metadata']['total_complexity'], 7)
        self.assertEqual(item['metadata']['time_budget_hours'], 3.0)
        self.assertEqual(item['metadata']['rationale'], 'Planned primary and secondary features for 3-hour period')

        client = test_http.HTTP()
        client.server = type('Server', (), {'store': self.store})()
        status, _, res = client.call('POST', '/api/slates', {
            'task_ids': [self.task['id']],
            'total_complexity': 3
        })
        self.assertEqual(status, 201)
        self.assertEqual(res['kind'], 'slate')

        with patch('workbench.mcp.request', return_value={}) as request:
            mcp.call('record_slate', {
                'task_ids': [self.task['id']],
                'total_complexity': 3,
                'time_budget_hours': 3.0,
                'rationale': 'Test slate'
            })
            self.assertEqual(request.call_args.args[1], '/api/slates')

        with self.assertRaises(Problem):
            self.store.record_slate({'task_ids': []}, 'worker-1')
        with self.assertRaises(Problem):
            self.store.record_slate({'task_ids': ['NONEXISTENT-99'], 'total_complexity': 3}, 'worker-1')
        with self.assertRaises(Problem):
            self.store.record_slate({'task_ids': [self.task['id']], 'total_complexity': -1}, 'worker-1')
        with self.assertRaises(Problem):
            self.store.record_slate(
                {'task_ids': [self.task['id']], 'total_complexity': 3, 'time_budget_hours': -1}, 'worker-1'
            )
