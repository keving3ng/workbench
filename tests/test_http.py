"""Exercise real HTTP parsing and routing without opening network sockets."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from workbench.server import Handler
from workbench.store import Store

class Socket:
    def __init__(self,request):self.input=io.BytesIO(request);self.output=bytearray()
    def makefile(self,*args):return self.input
    def sendall(self,data):self.output.extend(data)

class QuietHandler(Handler):
    def log_message(self,*args):pass

class HTTP(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.server=SimpleNamespace(store=Store(Path(self.directory.name)/'db.sqlite'))
    def tearDown(self):self.directory.cleanup()

    def call(self,method,path,body=None,auth=True,extra=None):
        headers={'Host':'localhost','Connection':'close'}
        if auth:headers.update({'X-Agent':'agent-one'})
        headers.update(extra or {})
        raw=json.dumps(body).encode() if body is not None else b''
        if raw:headers['Content-Length']=str(len(raw))
        request=(method+' '+path+' HTTP/1.0\r\n'+''.join(k+': '+v+'\r\n' for k,v in headers.items())+'\r\n').encode()+raw
        socket=Socket(request)
        QuietHandler(socket,('127.0.0.1',1234),self.server)
        head,content=bytes(socket.output).split(b'\r\n\r\n',1)
        status=int(head.split()[1])
        return status,head.decode(),json.loads(content) if b'application/json' in head else content

    def test_full_workflow_and_secret_redaction(self):
        self.assertEqual(self.call('GET','/api/projects',auth=False)[0],200)
        self.assertEqual(self.call('GET','/readyz',auth=False)[0],200)
        status,_,project=self.call('POST','/api/projects',{'id':'map','name':'MatchaMap','locations':{'mac':'/code/map'}})
        self.assertEqual(status,201)
        status,_,task=self.call('POST','/api/tasks',{'project_id':project['id'],'title':'Add offline cache','status':'ready','acceptance':'Saved cafes open offline'})
        self.assertEqual(status,201)
        status,_,claim=self.call('POST','/api/claim-next',{'project_id':'map'})
        self.assertEqual(status,200)
        status,_,_=self.call('PATCH','/api/tasks/'+task['id'],{'version':claim['version'],'status':'done','result':'Saved cafes work offline'},extra={'X-Claim-Token':claim['claim_token']})
        self.assertEqual(status,200)
        export=self.call('GET','/api/export')[2]
        self.assertNotIn(claim['claim_token'],json.dumps(export))
        self.assertEqual(export['tasks'][0]['status'],'done')

    def test_browser_without_key_and_csrf_header(self):
        self.assertEqual(self.call('GET','/api/projects',auth=False)[0],200)
        self.assertEqual(self.call('POST','/api/projects',{'id':'app','name':'App'},auth=False)[0],403)
        self.assertEqual(self.call('POST','/api/projects',{'id':'app','name':'App'},auth=False,extra={'X-Workbench-Request':'1'})[0],201)
        self.assertEqual(self.call('GET','/app.js',auth=False)[0],200)
        self.assertEqual(self.call('GET','/../../data/access-key',auth=False)[0],404)
        html=self.call('GET','/',auth=False)[2]
        self.assertNotIn(b'id="login"',html)
        self.assertNotIn(b'Sign out',html)

    def test_document_review_http_session_and_export(self):
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        task=self.call('POST','/api/tasks',{'project_id':'app','title':'Propose options','work_type':'proposal','status':'ready'})[2]
        status,_,doc=self.call('POST','/api/documents',{'task_id':task['id'],'title':'Options','content':'# Recommendation\nUse option A.'})
        self.assertEqual(status,201)
        submitted=self.call('POST','/api/documents/'+doc['id']+'/reviews',{'version':1,'revision':1,'action':'submit'})[2]
        action={'version':submitted['version'],'revision':1,'action':'approve','feedback':'Looks good'}
        self.assertEqual(self.call('POST','/api/documents/'+doc['id']+'/reviews',action)[0],403)
        self.assertEqual(len(self.call('GET','/api/documents?status=in_review&work_type=proposal')[2]['items']),1)
        status,_,approved=self.call('POST','/api/documents/'+doc['id']+'/reviews',action,auth=False,extra={'X-Workbench-Request':'1'})
        self.assertEqual(status,200)
        self.assertEqual(approved['status'],'approved')
        export=self.call('GET','/api/export')[2]
        self.assertEqual(export['schema_version'],4)
        self.assertEqual(export['documents'][0]['reviews'][-1]['actor'],'human')
        self.assertEqual(export['documents'][0]['revisions'][0]['content'],doc['content'])
        detail=self.call('GET','/api/tasks/'+task['id'])[2]
        self.assertEqual(detail['documents'][0]['id'],doc['id'])

    def test_project_memory_and_binary_download_routes(self):
        import base64
        self.call('POST','/api/projects',{'id':'app','name':'App'})
        status,_,doc=self.call('POST','/api/documents',{'project_id':'app','kind':'memory','title':'Convention','content':'Use the pinned runtime.'})
        self.assertEqual(status,201)
        self.assertEqual(self.call('GET','/api/projects/app/context')[2]['memories'][0]['id'],doc['id'])
        payload=b'\x00binary artifact\xff'
        status,_,artifact=self.call('POST','/api/artifacts',{'project_id':'app','filename':'report.bin','content_base64':base64.b64encode(payload).decode()})
        self.assertEqual(status,201)
        status,head,content=self.call('GET','/api/artifacts/'+artifact['id']+'/download')
        self.assertEqual(status,200);self.assertEqual(content,payload);self.assertIn('attachment;',head)
        self.assertEqual(self.call('GET','/api/artifacts/'+artifact['id']+'/download',auth=False)[0],200)

    def test_invalid_inputs(self):
        self.assertEqual(self.call('GET','/api')[0],200)
        self.assertIn('proposal',self.call('GET','/api/meta')[2]['work_types'])
        self.assertEqual(self.call('GET','/api/tasks?limit=oops')[0],400)
        self.assertEqual(self.call('POST','/api/tasks',[])[0],400)
        self.assertEqual(self.call('POST','/api/session',{'token':'wrong'},auth=False,extra={'X-Workbench-Request':'1'})[0],404)

if __name__=='__main__':unittest.main()
