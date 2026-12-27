import base64
import binascii
import hashlib
import json
import secrets
import sqlite3
import time
from collections.abc import Collection
from pathlib import PurePath

from workbench import project_page
from workbench.errors import page_numbers, require, require_choice, string

FIRST_PRINTABLE_ORD = 32
MAX_SOURCE_JSON_CHARS = 10000

MAX_ARTIFACT=10*1024*1024
WEBP_HEADER_BYTES = 12


def picture_type(content: bytes) -> str | None:
    if content.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if content.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if content.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if len(content) >= WEBP_HEADER_BYTES and content.startswith(b'RIFF') and content[8:12] == b'WEBP':
        return 'image/webp'
    return None


def artifact_value(row: sqlite3.Row) -> dict:
    value = dict(row)
    value['source'] = json.loads(value['source'])
    value.pop('source_key', None)
    return value


class Artifacts:
    def artifact(self, db: sqlite3.Connection, key: str, content: bool = False) -> dict:
        fields = (
            '*'
            if content
            else (
                'id,project_id,task_id,document_id,filename,mime_type,sha256,size,source,source_key,created_by,'
                'created_at'
            )
        )
        row=db.execute(f'SELECT {fields} FROM artifacts WHERE id=?',(key.upper(),)).fetchone()
        require(row is not None,f'Artifact not found: {key}',404)
        return artifact_value(row)

    def list_artifacts(self, filters: dict) -> list[dict]:
        sql='SELECT id FROM artifacts WHERE 1=1'
        args=[]
        for name in ('project_id','task_id','document_id'):
            if filters.get(name):
                sql+=f' AND {name}=?'
                args.append(filters[name] if name == 'project_id' else filters[name].upper())
        if filters.get('q'):
            sql+=' AND filename LIKE ?'
            args.append('%'+filters['q']+'%')
        limit, offset = page_numbers(filters, 100, 500)
        with self.connect() as db:
            self.require_project(db,filters.get('project_id'))
            return [
                self.artifact(db, r[0])
                for r in db.execute(sql + ' ORDER BY created_at DESC,id LIMIT ? OFFSET ?', [*args, limit, offset])
            ]

    def save_artifact(self, data: dict, actor: str, token: str = '') -> dict:
        filename=string(data,'filename',required=True,limit=240)
        require(
            filename == PurePath(filename).name
            and filename not in ('.', '..')
            and not any(ord(c) < FIRST_PRINTABLE_ORD for c in filename)
            and '\\' not in filename,
            'Use a simple artifact filename',
        )
        encoded=string(data,'content_base64',required=True,limit=14*1024*1024)
        try:
            content=base64.b64decode(encoded,validate=True)
        except (ValueError,binascii.Error):
            require(False,'content_base64 must be valid base64')
        require(0<len(content)<=MAX_ARTIFACT,'Artifacts must be 1 byte to 10 MiB')
        source=data.get('source',{})
        require(
            isinstance(source, dict) and len(json.dumps(source)) <= MAX_SOURCE_JSON_CHARS,
            'source must be a small metadata object',
        )
        source_key=string(data,'source_key',limit=500) or None
        with self.transaction() as db:
            project=string(data,'project_id',required=True)
            self.project(db,project)
            task_id=string(data,'task_id') or None
            doc_id=string(data,'document_id') or None
            if task_id:
                task=self.task(db,task_id)
                task_id=task['id']
                require(task['project_id']==project,'Task must belong to the artifact project')
                self.guard_claim(db,task_id,actor,token,required=task['status']=='in_progress' or bool(token))
            if doc_id:
                doc=self.document(db,doc_id)
                doc_id=doc['id']
                require(doc['project_id']==project,'Document must belong to the artifact project')
                if doc['task_id']:
                    require(not task_id or task_id==doc['task_id'],'Task and document scope disagree')
                    task=self.task(db,doc['task_id'])
                    task_id=task['id']
                    self.guard_claim(db,task_id,actor,token,required=task['status']=='in_progress' or bool(token))
            digest=hashlib.sha256(content).hexdigest()
            if source_key:
                old=db.execute('SELECT id,sha256,project_id FROM artifacts WHERE source_key=?',(source_key,)).fetchone()
                if old:
                    require(
                        old['project_id'] == project and old['sha256'] == digest,
                        'Artifact source key reused with different content',
                        409,
                    )
                    return self.artifact(db,old['id'])
            key='ART-'+secrets.token_hex(6).upper()
            mime=string(data,'mime_type',default='application/octet-stream',limit=150)
            db.execute(
                'INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    key,
                    project,
                    task_id,
                    doc_id,
                    filename,
                    mime,
                    digest,
                    len(content),
                    content,
                    json.dumps(source),
                    source_key,
                    actor,
                    time.time(),
                ),
            )
            self.event(db,task_id,project,'artifact_created',actor,json.dumps({'artifact_id':key,'filename':filename,'sha256':digest}))
            return self.artifact(db,key)

    def artifact_detail(self, key: str, content: bool = False) -> dict:
        with self.connect() as db:
            return self.artifact(db,key,content)

    def project_context(self, key: str, sections: Collection[str] | None = None) -> dict:
        allowed={'project','page','milestones','memories','documents','tasks'}
        if sections is not None:
            require(isinstance(sections, (list, tuple, set)), 'sections must be a list')
            for section in sections:
                require_choice(section, sorted(allowed), 'section')
            sections=set(sections)
        with self.connect() as db:
            key=self.project_key(db,key)
            page=project_page.current_page(db,key)
            if sections is None:
                sections={'project','page','memories'} if page else allowed-{'page'}
            result={}
            if 'page' in sections:
                result['page']=page
            if 'project' in sections:
                result['project']=self.project(db,key)
            else:
                self.project(db,key)
            if 'milestones' in sections:
                result['milestones']=self.milestones({'project_id':key})
            if 'memories' in sections:
                result['memories'] = [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,title,status,version,updated_at FROM documents WHERE project_id=? AND "
                        "kind='memory' AND status IN ('published','approved') ORDER BY updated_at DESC,id LIMIT 100",
                        (key,),
                    )
                ]
            if 'documents' in sections:
                result['documents']=self.list_documents({'project_id':key,'limit':30})
            if 'tasks' in sections:
                result['tasks']=self.listing({'project_id':key,'limit':30})
            result['usage'] = (
                'Read relevant memory/document IDs before work. Imported memory is historical context; verify against '
                'current code and live Keg configuration.'
            )
            return result
