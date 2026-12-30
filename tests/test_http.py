import base64
import gzip
import hashlib
import io
import json
import re
import sqlite3
import tempfile
import time
import unittest
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from session_fixture import BROWSER, signed_in

from workbench import mcp, store
from workbench.contract import contract_document, contract_problem, load_contract
from workbench.schema_version import MCP_SCHEMA_VERSION
from workbench.server import Handler
from workbench.store import Store

DECIDE = {'review_reason': 'decision', 'reason': 'Merge it?'}

class Socket:
    def __init__(self, request: bytes) -> None:
        self.input = io.BytesIO(request)
        self.output = bytearray()

    def makefile(self,*args) -> io.BytesIO:return self.input
    def sendall(self,data: bytes) -> None:self.output.extend(data)

class QuietHandler(Handler):
    def log_message(self,*args) -> None:pass

def traced(store: Store, call: Callable[..., object], *args: object) -> list[str]:
    statements: list[str] = []
    connect = store.connect

    def tracing() -> sqlite3.Connection:
        db = connect()
        db.set_trace_callback(statements.append)
        return db

    with patch.object(store, 'connect', tracing):
        call(*args)
    return statements


class HTTP(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.server=SimpleNamespace(store=Store(Path(self.directory.name)/'db.sqlite'))
    def call(
            self, method: str, path: str, body: dict | None = None, auth: bool = True, extra: dict | None = None
    ) -> tuple[int, str, object]:
        headers={'Host':'localhost','Connection':'close'}
        if auth:
            headers.update({'X-Agent': 'agent-one'})
        headers.update(extra or {})
        raw=json.dumps(body).encode() if body is not None else b''
        if raw:
            headers['Content-Length'] = str(len(raw))
        request = (
            method + ' ' + path + ' HTTP/1.0\r\n' + ''.join(k + ': ' + v + '\r\n' for k, v in headers.items()) + '\r\n'
        ).encode() + raw
        socket=Socket(request)
        QuietHandler(socket,('127.0.0.1',1234),self.server)
        head,content=bytes(socket.output).split(b'\r\n\r\n',1)
        status=int(head.split()[1])
        return status,head.decode(),json.loads(content) if b'application/json' in head else content

    def test_bench_398_answers_are_compressed_only_for_clients_that_accept_it(self) -> None:
        for path in ('/app.js', '/api'):
            _, plain_head, plain = self.call('GET', path)
            self.assertNotIn('Content-Encoding', plain_head)
            socket = Socket(f'GET {path} HTTP/1.0\r\nHost: localhost\r\nAccept-Encoding: br, gzip\r\n\r\n'.encode())
            QuietHandler(socket, ('127.0.0.1', 1234), self.server)
            head, packed = bytes(socket.output).split(b'\r\n\r\n', 1)
            self.assertIn(b'Content-Encoding: gzip', head)
            unpacked = gzip.decompress(packed)
            self.assertEqual(plain, unpacked if isinstance(plain, bytes) else json.loads(unpacked))

    def test_bench_398_reports_are_computed_once_until_report_data_is_posted(self) -> None:
        self.server.store.report_cache.fresh_seconds = 60
        with patch.object(self.server.store, 'idea_to_live', return_value={'weekly': []}) as report:
            for _ in range(2):
                self.call('GET', '/api/okr/idea-to-live')
            self.assertEqual(report.call_count, 1)
            self.call('POST', '/api/okr/history', {'rows': [{'day': '2026-12-01', 'metric': 'm', 'value': 1}]})
            self.call('GET', '/api/okr/idea-to-live')
            self.assertEqual(report.call_count, 2)

    def test_bench_144_static_files_revalidate_with_etag_and_api_stays_uncached(self) -> None:
        _, head, _body = self.call('GET', '/app.js', auth=False)
        etag = next(line.split(': ', 1)[1] for line in head.split('\r\n') if line.lower().startswith('etag:'))
        self.assertIn('Cache-Control: no-cache', head)
        status, _head, body = self.call('GET', '/app.js', auth=False, extra={'If-None-Match': etag})
        self.assertEqual((status, body), (304, b''))
        _status, head, _body = self.call('GET', '/api/projects')
        self.assertIn('Cache-Control: no-store', head)

    def test_bench_264_home_page_carries_its_own_recovery_script_and_says_when_javascript_is_off(self) -> None:
        _, head, body = self.call('GET', '/', auth=False)
        page = body.decode()
        inline = re.findall(r'<script>(.*?)</script>', page, re.DOTALL)
        self.assertEqual(len(inline), 1)
        digest = base64.b64encode(hashlib.sha256(inline[0].encode()).digest()).decode()
        self.assertIn(f"script-src 'self' 'sha256-{digest}';", head)
        self.assertLess(page.index('<script>'), page.index('<script src='))
        self.assertRegex(page, r'<p id="boot-message"[^>]*>[^<]+</p>\s*<noscript><p[^>]*>[^<]*JavaScript')
        _, head, _body = self.call('GET', '/app.js', auth=False)
        self.assertIn("script-src 'self';", head)

    def test_bench_103_internal_error_log_omits_exception_message_and_traceback(self) -> None:
        secret='wbt_'+'s3cret-value'
        with (
            patch.object(Store, 'stats', side_effect=RuntimeError(secret)),
            self.assertLogs('workbench.server', 'ERROR') as logs,
        ):
            status,_,body=self.call('GET','/api/stats?project_id='+secret)
        self.assertEqual((status,body),(500,{'error':'Internal error; inspect service logs'}))
        self.assertEqual(logs.output,['ERROR:workbench.server:Request failed: RuntimeError GET /api/stats'])
        self.assertFalse(logs.records[0].exc_info)

    def logged_lines(self, *requests: tuple) -> list[str]:
        lines: list[str] = []
        with patch.object(QuietHandler, 'log_message', lambda _handler, fmt, *args: lines.append(fmt % args)):
            for request in requests:
                self.call(*request)
        return lines

    def test_bench_155_request_log_line_has_six_fields(self) -> None:
        self.call('POST', '/api/projects', {'id': 'map', 'name': 'Map'})
        line = re.compile(r'^127\.0\.0\.1 (\S+) (\S+) (\d{3}) \d+ms (\d+)B actor=(\S+)( \(unauthenticated\))?$')
        cases = [
            (('GET', '/api/projects/map/context?x=1'), ('GET', '/api/projects/{id}/context', '200')),
            (('POST', '/api/tasks/batch', {'project_id': 'map', 'tasks': [
                {'ref_id': 'a', 'title': 'A', 'depends_on': ['b']},
                {'ref_id': 'b', 'title': 'B', 'depends_on': ['a']}]}), ('POST', '/api/tasks/batch', '409')),
            (('GET', '/api/stats'), ('GET', '/api/stats', '500')),
        ]
        for request, expected in cases:
            with self.subTest(status=expected[2]), patch.object(Store, 'stats', side_effect=RuntimeError('boom')):
                lines = self.logged_lines(request)
                self.assertEqual(len(lines), 1, lines)
                match = line.match(lines[0])
                self.assertIsNotNone(match, lines[0])
                self.assertEqual(match.groups()[:3], expected)
                self.assertEqual(match.group(5), 'agent-one')
                self.assertGreater(int(match.group(4)), 0)

    def test_bench_155_request_log_never_shows_tokens(self) -> None:
        secret = 'wbt_' + 'hunter2-secret'
        lines = self.logged_lines(
            ('GET', '/api/projects?token=' + secret, None, True, {'Authorization': 'Bearer ' + secret}),
            ('POST', '/api/tasks/T-1/claim?access_key=' + secret, {'token': secret}, True, {'X-Claim-Token': secret}),
        )
        socket = Socket(('GET /api/projects?token=' + secret + ' HTTP/1.1 junk\r\n\r\n').encode())
        with patch.object(QuietHandler, 'log_message', lambda _handler, fmt, *args: lines.append(fmt % args)):
            QuietHandler(socket, ('127.0.0.1', 1234), self.server)
        self.assertEqual(len(lines), 3, lines)
        self.assertFalse([line for line in lines if secret in line], lines)

    def test_bench_155_slow_write_transaction_names_operation(self) -> None:
        with patch.object(store, 'SLOW_WRITE_SECONDS', 0.0), self.assertLogs('workbench.store', 'WARNING') as logs:
            self.server.store.tick_schedules()
        self.assertRegex(logs.output[0], r'Slow write transaction: Schedules\.tick_schedules held .* for \d+ ms')

    def test_full_workflow_and_secret_redaction(self) -> None:
        self.assertEqual(self.call('GET','/api/projects',auth=False)[0],200)
        self.assertEqual(self.call('GET','/readyz',auth=False)[0],200)
        status,_,project=self.call('POST','/api/projects',{'id':'map','name':'TrailMap','locations':{'mac':'/code/map'}})
        self.assertEqual(status,201)
        self.assertEqual(project.get('active_tasks'),0)
        status, _, task = self.call('POST', '/api/tasks', {'project_id': project['id'], 'title': 'Add offline cache',
            'status': 'ready', 'acceptance': 'Saved cafes open offline'})
        self.assertEqual(status,201)
        status,_,projects=self.call('GET','/api/projects')
        self.assertEqual(status,200)
        map_p=next(p for p in projects['items'] if p['id']=='map')
        self.assertEqual(map_p['active_tasks'],1)
        status,_,claim=self.call('POST','/api/claim-next',{'project_id':'map'})
        self.assertEqual(status,200)
        status, _, _ = self.call('PATCH', '/api/tasks/' + task['id'], {'version': claim['version'], 'status': 'done',
            'result': 'Saved cafes work offline'}, extra={'X-Claim-Token': claim['claim_token']})
        self.assertEqual(status,200)
        status,_,projects=self.call('GET','/api/projects')
        self.assertEqual(status,200)
        map_p=next(p for p in projects['items'] if p['id']=='map')
        self.assertEqual(map_p['active_tasks'],0)
        export=self.call('GET','/api/export')[2]
        self.assertNotIn(claim['claim_token'],json.dumps(export))
        self.assertEqual(export['tasks'][0]['status'],'done')

    def test_browser_without_key_and_csrf_header(self) -> None:
        self.assertEqual(self.call('GET','/api/projects',auth=False)[0],200)
        self.assertEqual(self.call('POST','/api/projects',{'id':'app','name':'App'},auth=False)[0],403)
        self.assertEqual(self.call('POST','/api/projects',{'id':'app','name':'App'},auth=False,extra=BROWSER)[0],201)
        self.assertEqual(self.call('GET','/app.js',auth=False)[0],200)
        self.assertEqual(self.call('GET','/navigation.js',auth=False)[0],200)
        self.assertEqual(self.call('GET','/../../data/access-key',auth=False)[0],404)
        html=self.call('GET','/',auth=False)[2]
        self.assertNotIn(b'id="login"',html)
        self.assertNotIn(b'Sign out',html)
        self.assertIn(b'id="review-badge"',html)
        self.assertIn(b'href="/?view=reviews"',html)
        self.assertIn(b'href="/favicon.svg"',html)
        self.assertIn(b'href="/favicon.ico"',html)
        s_svg,h_svg,b_svg=self.call('GET','/favicon.svg',auth=False)
        self.assertEqual(s_svg, 200)
        self.assertIn('image/svg+xml', h_svg)
        self.assertIn(b'<svg', b_svg)
        s_ico,h_ico,b_ico=self.call('GET','/favicon.ico',auth=False)
        self.assertEqual(s_ico, 200)
        self.assertIn('image/x-icon', h_ico)
        self.assertTrue(b_ico.startswith(b'\x00\x00\x01\x00'))
        s_png,h_png,b_png=self.call('GET','/icon.png',auth=False)
        self.assertEqual(s_png,200)
        self.assertIn('image/png',h_png)
        self.assertTrue(b_png.startswith(b'\x89PNG'))

    def test_mixed_review_queue_and_task_review_decisions(self) -> None:
        kevin = signed_in(self.server)
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'web','name':'Web'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Review feature','status':'ready'})[2]
        doc = self.call(
            'POST', '/api/documents', {'task_id': task['id'], 'title': 'Implementation notes', 'content': 'Evidence'}
        )[2]
        self.call('POST','/api/documents/'+doc['id']+'/reviews',{'action':'submit','version':doc['version'],'revision':doc['revision']})
        proposal = self.call('POST', '/api/documents', {'project_id': 'web', 'kind': 'proposal',
            'title': 'Decision brief', 'content': 'Compare options'})[2]
        self.call('POST','/api/documents/'+proposal['id']+'/reviews',{'action':'submit','version':1,'revision':1})
        status,_,queue=self.call('GET','/api/reviews',auth=False)
        self.assertEqual(status, 200)
        self.assertEqual(len(queue['items']), 2)
        grouped=next(item for item in queue['items'] if item['task'])
        self.assertEqual((grouped['kind'], grouped['task']['id']), ('task+documents', task['id']))
        self.assertEqual(self.call('GET','/api/reviews?project_id=app',auth=False)[2]['items'],[grouped])
        self.assertEqual(self.call('GET','/api/review-count',auth=False)[2],{'count':2})
        self.assertEqual(self.call('GET','/api/task-counts?project_id=app')[2]['counts'],{'review':1})
        t2=self.call('POST','/api/tasks',{'project_id':'app','title':'Standalone review','status':'ready'})[2]
        self.call('PATCH','/api/tasks/'+t2['id'],{'version':t2['version'],'status':'review',**DECIDE,'result':'Evidence'})
        self.assertEqual(self.call('POST','/api/tasks/'+t2['id']+'/review',{'action':'reject','feedback':'Unsafe','version':2})[0],403)
        self.assertEqual(self.call('POST','/api/tasks/'+t2['id']+'/review',{'action':'reject','version':2},auth=False,extra=kevin)[0],400)
        status, _, changed = self.call(
            'POST', '/api/tasks/' + t2['id'] + '/review',
            {'version': 2, 'action': 'request_changes', 'feedback': 'Please add a rollback test.'}, auth=False,
            extra=kevin
        )
        self.assertEqual((status, changed['status']), (200, 'ready'))
        self.call('PATCH','/api/tasks/'+t2['id'],{'version':changed['version'],'status':'review',**DECIDE,'result':'Evidence'})
        status,_,approved=self.call('POST','/api/tasks/'+t2['id']+'/review',{'version':changed['version']+1,'action':'approve'},auth=False,extra=kevin)
        self.assertEqual((status, approved['status']), (200, 'done'))
        self.assertTrue(approved['result'])
        task3=self.call('POST','/api/tasks',{'project_id':'app','title':'Reject unsafe change','status':'ready'})[2]
        self.call('PATCH','/api/tasks/'+task3['id'],{'version':task3['version'],'status':'review',**DECIDE,'result':'Evidence'})
        status, _, rejected = self.call(
            'POST', '/api/tasks/' + task3['id'] + '/review',
            {'action': 'reject', 'feedback': 'Overwrites user data.', 'version': 2}, auth=False, extra=kevin
        )
        self.assertEqual((status, rejected['status']), (200, 'cancelled'))
        self.assertEqual(rejected['result'], 'Evidence')
        audit=self.call('GET','/api/audit?project_id=app',auth=False)[2]['items']
        self.assertTrue(any(item['kind']=='review_decided' for item in audit))

    def test_document_review_http_session_and_export(self) -> None:
        kevin = signed_in(self.server)
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'Propose options', 'work_type': 'planned',
            'status': 'ready'})[2]
        status, _, doc = self.call('POST', '/api/documents', {'task_id': task['id'], 'title': 'Options',
            'content': '# Recommendation\nUse option A.'})
        self.assertEqual(status,201)
        submitted=self.call('POST','/api/documents/'+doc['id']+'/reviews',{'version':1,'revision':1,'action':'submit'})[2]
        reject = {
            'action': 'reject', 'feedback': 'This proposal omits the required recovery path.',
            'version': submitted['version'], 'revision': 1
        }
        self.assertEqual(self.call('POST','/api/documents/'+doc['id']+'/reviews',reject)[0],403)
        self.assertEqual(len(self.call('GET','/api/documents?status=in_review&work_type=planned')[2]['items']),1)
        status,_,rejected=self.call('POST','/api/documents/'+doc['id']+'/reviews',reject,auth=False,extra=kevin)
        self.assertEqual((status, rejected['status']), (200, 'rejected'))
        self.assertEqual(rejected['reviews'][-1]['feedback'],reject['feedback'])
        doc2 = self.call('POST', '/api/documents', {'task_id': task['id'], 'title': 'Options v2',
            'content': '# Recommendation\nUse option B.'})[2]
        submitted2=self.call('POST','/api/documents/'+doc2['id']+'/reviews',{'version':1,'revision':1,'action':'submit'})[2]
        action={'version':submitted2['version'],'revision':1,'action':'approve','feedback':'Looks good'}
        status,_,approved=self.call('POST','/api/documents/'+doc2['id']+'/reviews',action,auth=False,extra=kevin)
        self.assertEqual((status, approved['status']), (200, 'approved'))
        export=self.call('GET','/api/export')[2]
        self.assertEqual(export['schema_version'],13)
        exported_doc2=next(d for d in export['documents'] if d['id']==doc2['id'])
        self.assertEqual(exported_doc2['reviews'][-1]['actor'],'human')
        self.assertEqual(exported_doc2['revisions'][0]['content'],doc2['content'])
        detail=self.call('GET','/api/tasks/'+task['id'])[2]
        self.assertEqual(len(detail['documents']),2)
        doc3=self.call('POST','/api/documents',{'task_id':task['id'],'title':'Options v3','content':'Pick one'})[2]
        decision={'questions':[{'id':'pick','prompt':'Which?','options':[{'id':'a','label':'A'},{'id':'b','label':'B'}]}]}
        asked=self.call('POST','/api/documents/'+doc3['id']+'/reviews',{'version':1,'revision':1,'action':'submit','decision':decision})[2]
        self.assertEqual(self.call('GET','/api/reviews',auth=False)[2]['items'][0]['documents'][0]['review_request']['actions'],['request_changes'])
        answer={'version':asked['version'],'revision':1,'action':'answer','answers':[{'question_id':'pick','option_ids':['b']}]}
        self.assertEqual(self.call('POST','/api/documents/'+doc3['id']+'/reviews',answer)[0],403)
        self.assertEqual(self.call('POST','/api/documents/'+doc3['id']+'/reviews',answer,auth=False,extra=kevin)[0],200)
        self.assertEqual(self.call('GET','/api/documents/'+doc3['id'])[2]['answers'],[{'question_id':'pick','option_ids':['b']}])

    def test_project_memory_and_binary_download_routes(self) -> None:
        import base64
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        status, _, doc = self.call('POST', '/api/documents', {'project_id': 'app', 'kind': 'memory',
            'title': 'Convention', 'content': 'Use the pinned runtime.'})
        self.assertEqual(status,201)
        self.assertEqual(self.call('GET','/api/projects/app/context')[2]['memories'][0]['id'],doc['id'])
        payload=b'\x00binary artifact\xff'
        status,_,artifact=self.call('POST','/api/artifacts',{'project_id':'app','filename':'report.bin','content_base64':base64.b64encode(payload).decode()})
        self.assertEqual(status,201)
        status,head,content=self.call('GET','/api/artifacts/'+artifact['id']+'/download')
        self.assertEqual(status, 200)
        self.assertEqual(content, payload)
        self.assertIn('attachment;', head)
        self.assertEqual(self.call('GET','/api/artifacts/'+artifact['id']+'/download',auth=False)[0],200)

    def test_bench_152_artifact_view_shows_only_real_pictures_inline(self) -> None:
        import base64
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        status, _, doc = self.call(
            'POST', '/api/documents', {'project_id': 'app', 'title': 'Visual ideas', 'content': 'Draft'},
        )
        self.assertEqual(status, 201)
        cases = (
            ('shot.png', 'image/png', b'\x89PNG\r\n\x1a\n' + b'\x00' * 16, 'image/png'),
            ('shot.jpg', 'image/jpeg', b'\xff\xd8\xff\xe0' + b'\x00' * 16, 'image/jpeg'),
            ('shot.webp', 'image/webp', b'RIFF\x10\x00\x00\x00WEBPVP8 ', 'image/webp'),
            ('shot.gif', 'image/gif', b'GIF89a' + b'\x00' * 16, 'image/gif'),
            ('logo.svg', 'image/svg+xml', b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>', None),
            ('page.html', 'text/html', b'<html><script>alert(1)</script></html>', None),
            ('fake.png', 'image/png', b'<html><script>alert(1)</script></html>', None),
        )
        for filename, declared, payload, served in cases:
            with self.subTest(filename=filename):
                status, _, artifact = self.call('POST', '/api/artifacts', {
                    'project_id': 'app', 'document_id': doc['id'], 'filename': filename, 'mime_type': declared,
                    'content_base64': base64.b64encode(payload).decode(),
                })
                self.assertEqual((status, artifact['task_id']), (201, None))
                status, head, content = self.call('GET', '/api/artifacts/' + artifact['id'] + '/view')
                self.assertEqual((status, content), (200, payload))
                self.assertIn('X-Content-Type-Options: nosniff', head)
                if served:
                    self.assertIn('Content-Type: ' + served + '\r\n', head)
                    self.assertIn('Content-Disposition: inline;', head)
                else:
                    self.assertIn('Content-Type: application/octet-stream', head)
                    self.assertIn('Content-Disposition: attachment;', head)
                    self.assertNotIn('inline', head)

    def test_invalid_inputs(self) -> None:
        self.assertEqual(self.call('GET','/api')[0],200)
        meta=self.call('GET','/api/meta')[2]
        self.assertIn('proposal',meta['work_types'])
        self.assertIn('wont_do',meta['cancellation_resolutions'])
        self.assertEqual(meta['mcp_schema_version'],MCP_SCHEMA_VERSION)
        self.assertEqual(self.call('GET','/api/tasks?limit=oops')[0],400)
        self.assertEqual(self.call('POST','/api/tasks',[])[0],400)
        self.assertEqual(self.call('POST','/api/session',{'token':'wrong'},auth=False,extra=BROWSER)[0],404)

    def test_bench_423_contract_file_matches_the_code_and_meta_carries_its_hash(self) -> None:
        committed = load_contract()
        self.assertIsNone(contract_problem(committed, contract_document()))
        self.assertEqual(self.call('GET', '/api/meta')[2]['contract'], committed)
        tickets = self.server.store
        with tickets.transaction() as db, self.assertRaisesRegex(ValueError, 'Unknown event kind'):
            tickets.event(db, None, None, 'unlisted_kind', 'agent', '{}')

    def test_bench_281_286_lists_refuse_a_limit_below_one_or_an_offset_outside_sqlite_range(self) -> None:
        lists = (
            '/api/tasks', '/api/events', '/api/milestones', '/api/schedules', '/api/artifacts', '/api/documents',
            '/api/search?q=x', '/api/tasks/ready-queue', '/api/tasks/interrupted', '/api/audit', '/api/your-actions',
        )
        for path in lists:
            joiner = '&' if '?' in path else '?'
            for page, status in (('limit=0', 400), ('limit=-1', 400), ('offset=-5', 400), ('limit=99999', 200),
                                 ('offset=99999999999999999999', 400), ('offset=9223372036854775807', 200)):
                with self.subTest(path=path, page=page):
                    self.assertEqual(self.call('GET', path + joiner + page)[0], status)

    def test_bench_suspect_trigger_with_non_numeric_now_answers_400(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/schedules',{'project_id':'app','title':'Nightly','interval_hours':12})
        for now in ('soon', [1], True):
            with self.subTest(now=now):
                self.assertEqual(self.call('POST','/api/schedules/APP-S1/trigger',{'now':now})[0],400)
        self.assertEqual(self.call('GET','/api/schedules/APP-S1')[2]['last_task_id'],None)

    def test_bench_154_ticket_read_shortens_events_unless_full(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Edit me','description':'draft 0'})[2]
        for n in range(1,6):
            task=self.call('PATCH','/api/tasks/'+task['id'],{'version':task['version'],'description':f'draft {n}'})[2]
        comment='c' * 3000
        self.call('POST','/api/tasks/'+task['id']+'/comments',{'body':comment})
        status,_,small=self.call('GET','/api/tasks/'+task['id'])
        self.assertEqual(status,200)
        self.assertEqual(json.dumps(small).count('draft'),1)
        self.assertEqual(small['events'][-1]['body'],comment)
        self.assertEqual(small['events'][-2]['fields'],['description'])
        full=self.call('GET','/api/tasks/'+task['id']+'?events=full')[2]
        self.assertEqual(full['events'],self.server.store.detail(task['id'])['events'])
        self.assertEqual(json.dumps(full['events']).count('draft'),6)
        self.assertEqual(self.call('GET','/api/tasks/'+task['id']+'?events=some')[0],400)
        with patch('workbench.mcp.request',return_value={}) as request:
            mcp.call('task',{'id':task['id'],'events':'full'})
            request.assert_called_with('GET','/api/tasks/'+task['id']+'?view=brief&events=full')

    def test_wont_do_and_priority_patch_over_http(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        status, _, task = self.call(
            'POST', '/api/tasks', {'project_id': 'app', 'title': 'Evaluate metric', 'status': 'ready', 'priority': 2}
        )
        self.assertEqual(status,201)
        status,_,p0=self.call('PATCH','/api/tasks/'+task['id'],{'version':task['version'],'priority':0},auth=False,extra=BROWSER)
        self.assertEqual((status, p0['priority']), (200, 0))
        status,_,cancelled=self.call('PATCH','/api/tasks/'+task['id'],{'version':p0['version'], 'status':'cancelled',
            'cancellation':{'resolution':'wont_do','reason':'Unsupported by upstream API'}},auth=False,extra=BROWSER)
        self.assertEqual((status, cancelled['status']), (200, 'cancelled'))
        self.assertEqual(cancelled['cancellation'],{'resolution':'wont_do','reason':'Unsupported by upstream API'})

    def test_next_task_endpoint(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App', 'locations': {'local': '/code/app'},
            'instructions': 'Follow instructions'})
        t1 = self.call('POST','/api/tasks',{'project_id':'app','title':'First task','status':'ready','priority':1})[2]
        t2 = self.call('POST','/api/tasks',{'project_id':'app','title':'Second task','status':'ready','priority':0})[2]

        status,_,res = self.call('POST','/api/tasks/next',{'project_id':'app'})
        self.assertEqual(status,200)
        self.assertIsNone(res['completed_task'])
        self.assertIsNotNone(res['next_task'])
        self.assertEqual(res['next_task']['id'],t2['id'])
        self.assertEqual(res['next_task']['priority'],0)
        self.assertEqual(res['next_task']['project']['locations'],{'local':'/code/app'})
        self.assertEqual(res['next_task']['project']['instructions'],'Follow instructions')
        t2_token = res['next_task']['claim_token']
        t2_ver = res['next_task']['version']

        status,_,res2 = self.call('POST','/api/tasks/next',{'complete_current':{'id':t2['id'],
            'version':t2_ver, 'claim_token':t2_token, 'result':'T2 finished cleanly'}, 'project_id':'app'})
        self.assertEqual(status,200)
        self.assertEqual(res2['completed_task']['id'],t2['id'])
        self.assertEqual(res2['completed_task']['status'],'done')
        self.assertEqual(res2['next_task']['id'],t1['id'])
        self.assertEqual(res2['next_task']['status'],'in_progress')

        t1_token = res2['next_task']['claim_token']
        t1_ver = res2['next_task']['version']
        status,_,res3 = self.call('POST','/api/tasks/next',{'complete_current':{'id':t1['id'],
            'version':t1_ver, 'claim_token':t1_token, 'result':'T1 finished cleanly'}, 'project_id':'app'})
        self.assertEqual(status,200)
        self.assertEqual(res3['completed_task']['id'],t1['id'])
        self.assertEqual(res3['completed_task']['status'],'done')
        self.assertIsNone(res3['next_task'])

    def test_interrupted_endpoint_and_claim_checkpoint(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Recover work','status':'ready','priority':1})[2]
        claim=self.call('POST','/api/tasks/'+task['id']+'/claim',{})[2]
        status, _, checkpoint = self.call('POST', '/api/tasks/' + task['id'] + '/checkpoint', {
            'worktree_path': '/tmp/bench', 'git_branch': 'task/bench', 'last_commit_sha': 'abc',
            'progress_summary': 'Implementing recovery'}, extra={'X-Claim-Token': claim['claim_token']})
        self.assertEqual(status,200)
        self.assertEqual(checkpoint['checkpoint']['last_commit_sha'],'abc')
        with self.server.store.transaction() as db:
            old=time.time()-301
            db.execute('UPDATE tasks SET updated_at=? WHERE id=?',(old,task['id']))
            db.execute(
                "UPDATE events SET created_at=? WHERE task_id=? AND kind IN ('claim','checkpoint')", (old, task['id'])
            )
        self.assertEqual(self.call('GET','/api/tasks/interrupted?project_id=app')[2]['items'][0]['id'],task['id'])
        recovered=self.call('POST','/api/tasks/'+task['id']+'/claim',{'reason':'Resume saved checkpoint.'})[2]
        self.assertEqual(recovered['checkpoint']['worktree_path'],'/tmp/bench')

    def _assert_schedule_history(self, trig: dict) -> None:
        status,_,detail=self.call('GET','/api/schedules/APP-S1')
        self.assertEqual(status,200)
        self.assertEqual(detail['last_task_id'],trig['task']['id'])
        self.assertEqual(len(detail['history']),1)
        self.assertEqual(detail['history'][0]['id'],trig['task']['id'])

        audit=self.call('GET','/api/audit?project_id=app&event_type=schedule')[2]['items']
        self.assertEqual(len(audit),1)
        self.assertEqual(audit[0]['task_id'],trig['task']['id'])
        self.assertEqual(audit[0]['metadata']['schedule_id'],'APP-S1')
        self.assertEqual(audit[0]['metadata']['task_id'],trig['task']['id'])

    def test_schedules_api_endpoints_and_manual_trigger(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'ops','name':'Ops'})

        status,_,sched=self.call('POST','/api/schedules',{
            'project_id':'app', 'title':'Daily backup check', 'description':'Verify offsite snapshots.',
            'acceptance':'Snapshots verified.', 'priority':1, 'labels':['backup','ops'],
            'recurrence':{'kind':'daily','time':'02:00'}
        })
        self.assertEqual(status,201)
        self.assertEqual(sched['id'],'APP-S1')
        self.assertEqual(sched['priority'],1)
        self.assertTrue(sched['enabled'])

        bad_status,_,_=self.call('POST','/api/schedules',{
            'project_id':'app', 'title':'Bad schedule', 'priority':3, 'recurrence':{'kind':'interval','hours':4}
        })
        self.assertEqual(bad_status,400)

        status,_,paused=self.call('POST','/api/schedules',{
            'project_id':'ops', 'title':'Ops cleanup', 'priority':2, 'enabled':False, 'interval_hours':12
        })
        self.assertEqual(status,201)
        self.assertFalse(paused['enabled'])

        all_items=self.call('GET','/api/schedules')[2]['items']
        self.assertEqual([s['id'] for s in all_items],['APP-S1','OPS-S1'])
        app_only=self.call('GET','/api/schedules?project_id=app')[2]['items']
        self.assertEqual([s['id'] for s in app_only],['APP-S1'])
        enabled_only=self.call('GET','/api/schedules?enabled=true')[2]['items']
        self.assertEqual([s['id'] for s in enabled_only],['APP-S1'])
        paused_only=self.call('GET','/api/schedules?enabled=false')[2]['items']
        self.assertEqual([s['id'] for s in paused_only],['OPS-S1'])

        status,_,updated=self.call('PATCH','/api/schedules/APP-S1',{
            'version':sched['version'], 'title':'Daily backup check v2', 'recurrence':{'kind':'interval','hours':6},
            'enabled':False
        })
        self.assertEqual(status,200)
        self.assertEqual(updated['title'],'Daily backup check v2')
        self.assertFalse(updated['enabled'])
        self.assertEqual(updated['status'],'paused')
        self.assertEqual(updated['recurrence']['hours'],6)

        status,_,trig=self.call('POST','/api/schedules/APP-S1/trigger',{})
        self.assertEqual(status,201)
        self.assertEqual(trig['task']['status'],'ready')
        self.assertEqual(trig['task']['priority'],1)
        self.assertEqual(trig['task']['title'],'Daily backup check v2')
        self.assertEqual(trig['schedule']['last_task_id'],trig['task']['id'])

        self._assert_schedule_history(trig)

    def test_stats_endpoint_global_and_project_scoped(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'ops','name':'Ops'})

        t1 = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'Ship API', 'status': 'ready',
            'priority': 0, 'work_type': 'planned'})[2]
        self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'Blocked task', 'status': 'blocked',
            'priority': 1, 'work_type': 'research', 'blocker': {'cause': 'external_system',
            'reason': 'Downstream outage', 'resolution': {'owner': 'external_party',
            'action': 'Wait for status page green'}}})[2]
        self.call('POST', '/api/tasks', {'project_id': 'ops', 'title': 'Cancelled task', 'status': 'cancelled',
            'priority': 3, 'work_type': 'experimental', 'cancellation': {'resolution': 'wont_do',
            'reason': 'No longer needed'}})[2]

        claimed=self.call('POST','/api/tasks/'+t1['id']+'/claim',{})[2]
        self.call('POST','/api/tasks/'+t1['id']+'/dispatches',{'machine':'mac','coordinator':'antigravity','model':'gemini-2.5-pro','effort':'medium','phase':'implementation'})
        self.call('PATCH','/api/tasks/'+t1['id'],{'version':claimed['version'],'status':'done','result':'Shipped'},extra={'X-Claim-Token':claimed['claim_token']})

        status,_,global_stats=self.call('GET','/api/stats')
        self.assertEqual(status,200)
        self.assertIsNone(global_stats['project_id'])
        self.assertEqual(global_stats['total_tasks'],3)
        self.assertEqual(global_stats['completed_tasks'],1)
        self.assertEqual(global_stats['active_tasks'],1)
        self.assertEqual(global_stats['cancelled_tasks'],1)
        self.assertEqual(global_stats['completion_percent'],50.0)
        self.assertEqual(global_stats['by_status']['done'],1)
        self.assertEqual(global_stats['by_status']['blocked'],1)
        self.assertEqual(global_stats['by_status']['cancelled'],1)
        self.assertEqual(global_stats['by_priority']['P0'],1)
        self.assertEqual(global_stats['by_priority']['P1'],1)
        self.assertEqual(global_stats['by_priority']['P3'],1)
        self.assertEqual(global_stats['blockers']['total_blocked'],1)
        self.assertEqual(global_stats['blockers']['by_cause'].get('external_system'),1)
        self.assertEqual(global_stats['dispatches']['total_dispatches'],1)
        self.assertEqual(global_stats['dispatches']['by_model'].get('gemini-2.5-pro'),1)
        self.assertEqual(global_stats['dispatches']['by_coordinator'].get('antigravity'),1)
        self.assertEqual(global_stats['turnaround']['completed_with_duration'],1)
        self.assertIsNotNone(global_stats['turnaround']['average_seconds'])

        status,_,app_stats=self.call('GET','/api/stats?project_id=app')
        self.assertEqual(status,200)
        self.assertEqual(app_stats['project_id'],'app')
        self.assertEqual(app_stats['total_tasks'],2)
        self.assertEqual(app_stats['completed_tasks'],1)
        self.assertEqual(app_stats['cancelled_tasks'],0)
        self.assertEqual(app_stats['completion_percent'],50.0)

        missing_status,_,_=self.call('GET','/api/stats?project_id=nonexistent')
        self.assertEqual(missing_status,404)

    def test_bench_151_dashboard_endpoint_aggregates_homepage_charts(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'ops','name':'Ops'})
        done=self.call('POST','/api/tasks',{'project_id':'app','title':'Ship','status':'ready'})[2]
        self.call('POST','/api/tasks',{'project_id':'ops','title':'Wait','status':'blocked','blocker':{
            'cause':'external_system','reason':'Needs a key','resolution':{'owner':'user','action':'Add the key'}}})
        self.call('POST','/api/tasks',{'project_id':'ops','title':'Merged','status':'blocked','blocker':{
            'cause':'release','reason':'Merged','resolution':{'owner':'agent','action':'Ship it'}}})
        claimed=self.call('POST','/api/tasks/'+done['id']+'/claim',{})[2]
        self.call('PATCH','/api/tasks/'+done['id'],{'version':claimed['version'],'status':'done','result':'Shipped'},
                  extra={'X-Claim-Token':claimed['claim_token']})

        status,_,data=self.call('GET','/api/dashboard?tz=60')
        self.assertEqual(status,200)
        self.assertEqual(data['throughput']['series'],[{'key':'app','counts':[0]*29+[1],'total':1}])
        self.assertEqual((sum(data['flow']['created']),sum(data['flow']['done']),data['flow']['net']),(3,1,2))
        self.assertEqual(data['cycle_time']['weeks'][-1]['count'],1)
        self.assertEqual(data['cycle_time']['distribution'][0],{'label':'< 1h','count':1})
        self.assertEqual(data['wip']['counts']['blocked'],2)
        self.assertEqual(data['wip']['blocked_by_owner'],{'user':1,'agent':0,'other':0,'release':1})
        self.assertEqual([(p['project_id'],p['done']) for p in data['projects']],[('app',1),('ops',0)])
        self.assertEqual(data['agents']['series'][0]['key'],'agent-one')
        self.assertEqual((len(data['heatmap']['counts']),data['heatmap']['counts'][-1]),(182,1))
        self.assertEqual((data['burndown']['done'][0]['tickets'],data['burndown']['queues']['blocked_user']['tickets']),(1,1))
        self.assertNotIn('claim_token',json.dumps(data))

        self.assertIs(self.server.store.dashboard({'tz':'60'}),self.server.store.dashboard({'tz':'60'}))
        self.call('POST','/api/tasks',{'project_id':'app','title':'Next','status':'ready'})
        self.assertEqual(sum(self.call('GET','/api/dashboard?tz=60')[2]['flow']['created']),4)
        self.assertEqual(self.call('GET','/api/dashboard?project_id=ops')[2]['wip']['counts']['blocked'],2)
        self.assertEqual(self.call('GET','/api/dashboard?project_id=nope')[0],404)
        self.assertEqual([self.call('GET',path+'?tz=9999')[0] for path in ('/api/dashboard','/api/roadmap')],[400,400])

    def _assert_search_hits(self, items: list[dict], t1: dict, c1: dict, d1: dict) -> None:
        comment_hit=next(item for item in items if item['kind']=='comments')
        self.assertEqual(comment_hit['parent_id'],t1['id'])
        self.assertEqual(comment_hit['task_id'],t1['id'])
        self.assertEqual(comment_hit['comment_id'],c1['id'])
        self.assertEqual(comment_hit['title'],t1['title'])
        self.assertEqual(comment_hit['author'],'agent-one')
        self.assertIn('[starvation]',comment_hit['snippet'])
        self.assertIsInstance(comment_hit['created_at'],float)

        doc_hit=next(item for item in items if item['kind']=='documents')
        self.assertEqual(doc_hit['parent_id'],d1['id'])
        self.assertEqual(doc_hit['document_id'],d1['id'])
        self.assertEqual(doc_hit['document_kind'],'memory')
        self.assertEqual(doc_hit['title'],'SQLite Concurrency Guide')
        self.assertIn('[starvation]',doc_hit['snippet'])

    def test_search_endpoint_across_comments_documents_and_tasks(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'ops','name':'Ops'})

        t1 = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'Investigate SQLite WAL locking',
            'description': 'Encountered SQLITE_BUSY during concurrent checkpointing', 'status': 'ready'})[2]
        t2 = self.call(
            'POST', '/api/tasks',
            {'project_id': 'ops', 'title': 'Deploy proxy', 'description': 'Configure nginx upstream', 'status': 'ready'}
        )[2]

        c1 = self.call('POST', '/api/tasks/' + t1['id'] + '/comments',
            {'body': 'Root cause: checkpoint starvation when reader holds snapshot.'})[2]
        self.call('POST','/api/tasks/'+t2['id']+'/comments',{'body':'Verified TLS certificates on edge router.'})

        d1 = self.call('POST', '/api/documents', {'project_id': 'app', 'kind': 'memory',
            'title': 'SQLite Concurrency Guide',
            'content': 'Always set busy_timeout and avoid long read transactions to prevent starvation.'})[2]
        self.call('POST', '/api/documents', {'project_id': 'ops', 'kind': 'document', 'title': 'Router Runbook',
            'content': 'Restart keepalived if VIP drifts.'})[2]

        status,_,res=self.call('GET','/api/search?q=starvation')
        self.assertEqual(status,200)
        self.assertEqual(res['query'],'starvation')
        self.assertEqual(len(res['items']),2)
        kinds={item['kind'] for item in res['items']}
        self.assertEqual(kinds,{'comments','documents'})

        self._assert_search_hits(res['items'],t1,c1,d1)

        status,_,only_comments=self.call('GET','/api/search?q=starvation&kind=comments')
        self.assertEqual(status,200)
        self.assertEqual(len(only_comments['items']),1)
        self.assertEqual(only_comments['items'][0]['kind'],'comments')

        status,_,only_tasks=self.call('GET','/api/search?q=SQLITE_BUSY&kind=tasks')
        self.assertEqual(status,200)
        self.assertEqual(len(only_tasks['items']),1)
        self.assertEqual(only_tasks['items'][0]['kind'],'tasks')
        self.assertEqual(only_tasks['items'][0]['parent_id'],t1['id'])
        self.assertIn('[SQLITE_BUSY]',only_tasks['items'][0]['snippet'])

        status,_,ops_res=self.call('GET','/api/search?q=router&project_id=ops')
        self.assertEqual(status,200)
        self.assertEqual(len(ops_res['items']),2)
        self.assertTrue(all(item['project_id']=='ops' for item in ops_res['items']))

        status,_,_sanitized=self.call('GET','/api/search?q=SQLITE_BUSY%20%22OR%22%20*:(test)')
        self.assertEqual(status,200)

        self.assertEqual(self.call('GET','/api/search')[0],400)
        self.assertEqual(self.call('GET','/api/search?q=starvation&kind=invalid')[0],400)
        self.assertEqual(self.call('GET','/api/search?q=starvation&project_id=missing')[0],404)

    def test_bench_276_memory_kind_filters_search_on_document_kind(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task = self.call('POST','/api/tasks',{'project_id':'app','title':'Plan quokka rollout'})[2]
        self.call('POST','/api/tasks/'+task['id']+'/comments',{'body':'quokka comment'})
        for kind in ('memory','proposal'):
            note = {'project_id':'app','kind':kind,'title':kind,'content':'quokka notes'}
            self.assertEqual(self.call('POST','/api/documents',note)[0],201)
        for query,expected in (
            ('memory',[('documents','memory')]),
            ('memories',[('documents','memory')]),
            ('documents',[('documents','memory'),('documents','proposal')]),
            ('memory,comments',[('comments',None),('documents','memory')]),
            ('memory,documents',[('documents','memory'),('documents','proposal')]),
        ):
            with self.subTest(kind=query):
                status,_,res = self.call('GET','/api/search?q=quokka&kind='+query)
                self.assertEqual(status,200)
                hits = sorted((item['kind'],item['document_kind']) for item in res['items'])
                self.assertEqual(hits,expected)

    def test_bench_284_285_unicode_forms_and_underscore_terms_still_match(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task = self.call('POST','/api/tasks',{'project_id':'app','title':'Fix r\u00e9sum\u00e9 parser'})[2]
        for query in ('r\u00e9sum\u00e9','re\u0301sume\u0301','fix _ parser','fix __ parser'):
            with self.subTest(query=query):
                status,_,res = self.call('GET','/api/search?q='+urllib.parse.quote(query))
                self.assertEqual((status,[item['parent_id'] for item in res['items']]),(200,[task['id']]))
        self.assertEqual(self.call('GET','/api/search?q=___')[0],400)

    def test_workspace_initiative_without_project_over_http(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'api','name':'API'})
        status,_,initiative=self.call('POST','/api/milestones',{'title':'Convert workflows from md to html'})
        self.assertEqual(status,201)
        self.assertIsNone(initiative['project_id'])
        self.assertEqual(initiative['scope'],'workspace')
        for project in ('app','api'):
            self.assertEqual(self.call('POST', '/api/tasks', {'project_id': project, 'title': project + ' work',
                'status': 'ready', 'milestone_id': initiative['id']})[0], 201)
        detail=self.call('GET','/api/milestones/'+initiative['id'])[2]
        self.assertEqual({t['project_id'] for t in detail['tasks']},{'app','api'})
        self.assertEqual(detail['progress']['work_items'],2)
        self.assertIn(initiative['id'],{m['id'] for m in self.call('GET','/api/milestones')[2]['items']})
        self.assertIn(initiative['id'],{m['id'] for m in self.call('GET','/api/milestones?project_id=api')[2]['items']})
        self.assertEqual(
            [m['id'] for m in self.call('GET', '/api/milestones?scope=workspace')[2]['items']], [initiative['id']]
        )
        self.assertEqual(self.call('GET','/api/milestones?scope=other')[0],400)

    def test_batch_create_tasks_hierarchy_relative_dependencies_and_atomic_rollback(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        milestone=self.call('POST','/api/milestones',{'project_id':'app','title':'MVP Launch','status':'active'})[2]

        bad_batch={'project_id':'app', 'tasks':[{'ref_id':'parent','title':'Valid parent','status':'ready'},
            {'title':'Invalid priority','priority':99,'status':'ready'}]}
        status,_,_=self.call('POST','/api/tasks/batch',bad_batch)
        self.assertEqual(status,400)
        self.assertEqual(len(self.call('GET','/api/tasks?project_id=app')[2]['items']),0)

        cycle_batch={'project_id':'app', 'tasks':[{'ref_id':'a','title':'Task A','depends_on':['b']}, {'ref_id':'b',
            'title':'Task B','depends_on':['a']}]}
        self.assertEqual(self.call('POST','/api/tasks/batch',cycle_batch)[0],409)
        self.assertEqual(len(self.call('GET','/api/tasks?project_id=app')[2]['items']),0)

        valid_batch={'project_id':'app', 'idempotency_key':'intake-batch-1', 'tasks':[{'ref_id': 'epic',
            'title': 'Parent epic', 'milestone_id': milestone['id'], 'status': 'ready', 'priority': 1, 'complexity': 5},
            {'ref_id': 'step1', 'title': 'Subtask 1: Schema', 'parent_id': 'epic', 'status': 'ready',
            'priority': 1, 'complexity': 2}, {'ref_id': 'step2', 'title': 'Subtask 2: API', 'parent_id': '#0',
            'depends_on': ['step1'], 'status': 'ready', 'priority': 2, 'complexity': 3}]}
        status,_,created=self.call('POST','/api/tasks/batch',valid_batch)
        self.assertEqual(status,201)
        self.assertEqual(created['count'],3)
        epic,step1,step2=created['items']
        self.assertEqual(epic['id'],'APP-1')
        self.assertEqual(step1['id'],'APP-2')
        self.assertEqual(step2['id'],'APP-3')
        self.assertEqual(step1['parent_id'],epic['id'])
        self.assertEqual(step2['parent_id'],epic['id'])
        self.assertEqual(step2['depends_on'],[step1['id']])
        self.assertEqual(step2['blocked_by'],[step1['id']])
        self.assertEqual(step1['effective_milestone_id'],milestone['id'])
        self.assertEqual(step2['effective_milestone_id'],milestone['id'])

        status2,_,retry=self.call('POST','/api/tasks/batch',valid_batch)
        self.assertEqual(status2,201)
        self.assertEqual([t['id'] for t in retry['items']],['APP-1','APP-2','APP-3'])
        self.assertEqual(len(self.call('GET','/api/tasks?project_id=app')[2]['items']),3)

        audit_created=self.call('GET','/api/audit?project_id=app&event_type=created')[2]['items']
        self.assertEqual({e['task_id'] for e in audit_created},{'APP-1','APP-2','APP-3'})

    def test_document_diff_endpoint_and_mcp(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        d=self.call('POST','/api/documents',{'project_id':'app','kind':'memory','title':'Guide','content':'one\ntwo\nthree'})[2]
        status,_,base=self.call('GET','/api/documents/'+d['id']+'/diff')
        self.assertEqual(status, 200)
        self.assertEqual((base['from_revision'], base['to_revision']), (1, 1))
        self.assertFalse(base['changed'])
        self.assertEqual(base['stats'], {'added': 0, 'removed': 0, 'modified': 0})
        d2 = self.call('PATCH', '/api/documents/' + d['id'], {'version': d['version'], 'title': 'Guide v2',
            'content': 'one\nTWO\nthree\nfour'})[2]
        status,_,diff=self.call('GET','/api/documents/'+d['id']+'/diff')
        self.assertEqual(status, 200)
        self.assertEqual((diff['from_revision'], diff['to_revision']), (1, 2))
        self.assertEqual(diff['stats'],{'added':2,'removed':1,'modified':1})
        self.assertIn('-two', diff['unified_diff'])
        self.assertIn('+TWO', diff['unified_diff'])
        self.assertIn('+four', diff['unified_diff'])
        self.assertEqual(diff['title'], {'from': 'Guide', 'to': 'Guide v2', 'changed': True})
        self.assertTrue(diff['changed'])
        self.assertEqual(self.call('GET','/api/documents/'+d['id']+'/diff?from_revision=1&to_revision=2')[2]['stats'],diff['stats'])
        self.call('PATCH','/api/documents/'+d['id'],{'version':d2['version'],'title':'Guide v3'})[2]
        only_title=self.call('GET','/api/documents/'+d['id']+'/diff')[2]
        self.assertTrue(only_title['changed'])
        self.assertEqual(only_title['stats'], {'added': 0, 'removed': 0, 'modified': 0})
        self.assertEqual(only_title['unified_diff'], '')
        self.assertEqual(self.call('GET','/api/documents/'+d['id']+'/diff?from_revision=1&to_revision=9')[0],404)
        self.assertEqual(self.call('GET','/api/documents/'+d['id']+'/diff?from_revision=abc')[0],400)
        self.assertEqual(self.call('GET','/api/documents/DOC-MISSING/diff')[0],404)

    def test_ready_queue_excludes_blocked_orders_by_priority_and_claim_draws_from_it(self) -> None:
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        self.call('POST','/api/projects',{'id':'ops','name':'Ops'})
        def mk(**kw):
            return self.call('POST','/api/tasks',{'project_id':'app','status':'ready',**kw})[2]
        low=mk(title='Low old',priority=3)
        prereq=mk(title='Prereq P2',priority=2)
        blocked=mk(title='Blocked P0',priority=0,depends_on=[prereq['id']])
        p1_old=mk(title='P1 first',priority=1)
        p1_new=mk(title='P1 second',priority=1,work_type='research')
        needs_spec = self.call(
            'POST', '/api/tasks', {'project_id': 'app', 'title': 'Not ready', 'status': 'needs_spec', 'priority': 0}
        )[2]
        parent=mk(title='Parent with open child',priority=0)
        child=mk(title='Child P3',priority=3,parent_id=parent['id'])
        mk_ops=self.call('POST','/api/tasks',{'project_id':'ops','title':'Ops P0','status':'ready','priority':0})[2]
        status,_,q=self.call('GET','/api/tasks/ready-queue?project_id=app')
        self.assertEqual(status,200)
        ids=[t['id'] for t in q['items']]
        self.assertEqual(ids,[p1_old['id'],p1_new['id'],prereq['id'],low['id'],child['id']])
        self.assertNotIn(blocked['id'], ids)
        self.assertNotIn(needs_spec['id'], ids)
        self.assertNotIn(parent['id'], ids)
        self.assertEqual(
            [t['id'] for t in self.call('GET', '/api/tasks/ready-queue?project_id=app&work_type=research')[2]['items']],
            [p1_new['id']],
        )
        self.assertEqual(
            [t['id'] for t in self.call('GET', '/api/tasks/ready-queue?project_id=ops')[2]['items']], [mk_ops['id']]
        )
        self.assertEqual(self.call('GET','/api/tasks/ready-queue?project_id=app&work_type=bogus')[0],400)
        self.assertEqual(self.call('GET','/api/tasks/ready-queue?project_id=nope')[0],404)
        for ticket in (p1_new, child):
            self.call('PATCH', f"/api/tasks/{ticket['id']}", {
                'version': ticket['version'], 'impact': 3, 'confidence': 100, 'complexity': 1})
        scored = [t['id'] for t in self.call('GET', '/api/tasks/ready-queue?project_id=app')[2]['items']]
        self.assertEqual(scored, [p1_new['id'], p1_old['id'], prereq['id'], child['id'], low['id']])
        first=self.call('POST','/api/claim-next',{'project_id':'app'})[2]
        self.assertEqual(first['id'],p1_new['id'])
        self.assertNotIn(
            first['id'], [t['id'] for t in self.call('GET', '/api/tasks/ready-queue?project_id=app')[2]['items']]
        )
        second=self.call('POST','/api/claim-next',{'project_id':'app'})[2]
        self.assertEqual(second['id'],p1_old['id'])
        third=self.call('POST','/api/claim-next',{'project_id':'app'})[2]
        self.assertEqual(third['id'],prereq['id'])
        self.assertEqual(self.server.store.next_task({'project_id': 'app'}, 'peek')['next_task']['id'], child['id'])
        self.call('PATCH','/api/tasks/'+prereq['id'],{'version':third['version'],'status':'done','result':'ok'},extra={'X-Claim-Token':third['claim_token']})
        self.assertEqual(self.call('GET','/api/tasks/ready-queue?project_id=app')[2]['items'][0]['id'],blocked['id'])
