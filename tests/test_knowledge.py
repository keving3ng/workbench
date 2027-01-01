import base64
import hashlib
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from workbench.client import request
from workbench.store import Problem, Store

ROOT=Path(__file__).resolve().parents[1]
def script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(module: ModuleType, argv: list[str]) -> None:
    with patch('sys.argv', argv), patch.dict(os.environ, WORKBENCH_STRICT_SCHEMA='1'), redirect_stdout(io.StringIO()):
        module.main()


class Knowledge(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'store.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def test_standalone_memory_context_versions_and_export(self) -> None:
        doc = self.store.save_document({'project_id': 'app', 'kind': 'memory', 'title': 'Build convention',
            'source': {'path': 'MEMORY.md'}, 'content': 'Use the local toolchain.\n'}, 'agent')
        self.assertIsNone(doc['task_id'])
        self.assertEqual(doc['status'], 'published')
        self.assertEqual(self.store.project_context('app')['memories'][0]['id'],doc['id'])
        with (patch.object(self.store, 'milestones', side_effect=AssertionError('unrequested milestones loaded')),
              patch.object(self.store, 'list_documents', side_effect=AssertionError('unrequested documents loaded')),
              patch.object(self.store, 'listing', side_effect=AssertionError('unrequested tasks loaded'))):
            focused=self.store.project_context('app',['project','memories'])
        self.assertEqual(set(focused),{'project','memories','usage'})
        self.assertEqual(focused['memories'][0]['id'],doc['id'])
        change = {'version': doc['version'], 'title': doc['title'], 'content': 'Use the pinned toolchain.\n'}
        edited = self.store.save_document(change, 'agent', doc['id'])
        self.assertEqual(edited['revisions'][1]['content'],'Use the local toolchain.\n')
        with self.assertRaises(Problem):
            self.store.save_document({'version': 1, 'content': 'Stale', 'title': 'Build'}, 'other', doc['id'])
        self.assertEqual(self.store.list_documents({'project_id':'app','kind':'memory','q':'pinned'})[0]['id'],doc['id'])
        self.assertEqual(self.store.export()['documents'][0]['kind'],'memory')
        self.assertIn('tasks', self.store.project_context('app'))
        page = self.store.save_document({'project_id': 'app', 'title': 'Project page', 'content': 'now'}, 'worker')
        note = self.store.save_document({'project_id':'app','title':'Note','content':'x','kind':'memory'}, 'worker')
        with self.assertRaises(Problem):
            self.store.save_project({'id': 'app', 'page_id': note['id']}, 'worker')
        self.store.save_project({'id': 'app', 'page_id': page['id']}, 'worker')
        self.store.save_document({**page, 'content': 'later'}, 'other', page['id'])
        context = self.store.project_context('app')
        self.assertEqual({'project', 'page', 'memories', 'usage'}, set(context))
        self.assertEqual(('later', 'other'), (context['page']['content'], context['page']['updated_by']))
        self.assertIn('tasks', self.store.project_context('app', ['tasks']))
        with self.store.transaction() as db:
            db.execute("UPDATE documents SET kind='memory' WHERE id=?", (page['id'],))
        self.store.save_project({'id': 'app', 'name': 'Renamed'}, 'worker')
        self.assertNotIn('page', self.store.project_context('app'))

    def test_standalone_proposal_review_has_no_fake_task(self) -> None:
        plan = {'project_id': 'app', 'kind': 'proposal', 'title': 'Plan', 'content': 'Compare options'}
        doc = self.store.save_document(plan, 'agent')
        with self.assertRaises(Problem):
            self.store.review_document(doc['id'], {'action': 'publish', 'version': 1, 'revision': 1}, 'agent')
        submitted=self.store.review_document(doc['id'],{'action':'submit','version':1,'revision':1},'agent')
        approval = {'action': 'approve', 'version': submitted['version'], 'revision': 1}
        approved=self.store.review_document(doc['id'], approval, 'human', human=True)
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(self.store.listing({}), [])

    def test_artifact_bytes_scope_idempotency_and_backup(self) -> None:
        raw = b'\x00\x01binary report\xff'
        payload = {'project_id': 'app', 'filename': 'report.bin', 'source_key': 'report-1',
                   'content_base64': base64.b64encode(raw).decode()}
        artifact=self.store.save_artifact(payload,'agent')
        self.assertEqual(self.store.save_artifact(payload,'agent')['id'],artifact['id'])
        self.assertEqual(self.store.artifact_detail(artifact['id'],True)['content'],raw)
        self.assertNotIn('content',self.store.list_artifacts({})[0])
        self.assertEqual(base64.b64decode(self.store.export()['artifacts'][0]['content_base64']),raw)
        self.store.backup(self.root / 'backup.db')
        restored = Store(self.root / 'backup.db').artifact_detail(artifact['id'], True)
        self.assertEqual(restored['sha256'], hashlib.sha256(raw).hexdigest())
        with self.assertRaises(Problem):
            self.store.save_artifact({**payload, 'filename': '../escape'}, 'agent')
        with self.assertRaises(Problem):
            self.store.save_artifact({**payload, 'content_base64': 'invalid!'}, 'agent')

    def test_local_adapter_provides_same_agent_operations(self) -> None:
        with patch.dict(os.environ,{'WORKBENCH_DB':str(self.path),'WORKBENCH_AGENT':'local-worker'}):
            body = {'project_id': 'app', 'kind': 'memory', 'title': 'Context', 'content': 'Remember this'}
            doc = request('POST', '/api/documents', body)
            self.assertEqual(request('GET','/api/projects/app/context')['memories'][0]['id'],doc['id'])
            self.assertEqual(request('GET','/api/documents/'+doc['id'])['content'],'Remember this')

    def test_v2_documents_reviews_and_sources_migrate_without_broken_refs(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Plan'}, 'human')
        doc = self.store.save_document({'task_id': task['id'], 'title': 'Old doc', 'content': 'Old bytes'}, 'writer')
        self.store.review_document(doc['id'],{'action':'submit','version':1,'revision':1},'writer')
        with sqlite3.connect(self.path) as db:
            db.execute('PRAGMA foreign_keys=OFF')
            db.executescript('''CREATE TABLE old_docs(id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES \
tasks(id),title TEXT,content TEXT,status TEXT,revision INTEGER,version INTEGER,created_by TEXT,created_at \
REAL,updated_at REAL);
                INSERT INTO old_docs SELECT \
id,task_id,title,content,status,revision,version,created_by,created_at,updated_at FROM documents;
                DROP TABLE documents; ALTER TABLE old_docs RENAME TO documents;
                ALTER TABLE document_revisions DROP COLUMN source; PRAGMA user_version=2;''')
        store = Store(self.path)
        new = store.document_detail(doc['id'])
        self.assertEqual(new['project_id'], 'app')
        self.assertEqual(new['reviews'][0]['action'], 'submit')
        self.assertEqual(new['content'], 'Old bytes')
        with store.connect() as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        with self.store.connect() as db:
            db.execute('ALTER TABLE projects DROP COLUMN page_id')
        (self.root / 'agent-backend.json').write_text('{"mode": "frozen"}')
        self.assertIn('tasks', Store(self.path).project_context('app'))
        (self.root / 'agent-backend.json').unlink()
        self.assertEqual('', Store(self.path).project_context('app')['project']['page_id'])

    def test_bench_417_installer_preserves_settings_and_is_idempotent(self) -> None:
        module = script('configure_codex')
        home = self.root / 'codex'
        home.mkdir()
        router = self.root / 'router.md'
        router.write_text('# Existing router\n')
        (home/'config.toml').write_text('model = "existing-model"\n[mcp_servers.other]\ncommand = "other"\n')
        (home/'AGENTS.md').write_text('Keep my instructions.\n')
        argv=['configure_codex','--apply','--codex-home',str(home),'--router',str(router)]
        run(module, argv)
        snapshot = (home / 'config.toml').read_text()
        self.assertIn('existing-model', snapshot)
        self.assertIn('mcp_servers.other', snapshot)
        self.assertIn('Keep my instructions.',(home/'AGENTS.md').read_text())
        run(module, argv)
        self.assertEqual((home/'config.toml').read_text(),snapshot)
        for header in ('[[hooks]]', '[[ hooks.stop ]] # mine', '[projects."/a]b"]'):
            (home/'config.toml').write_text(snapshot+header+'\nname = "keep"\n')
            run(module, argv)
            self.assertIn(header+'\nname = "keep"\n', (home/'config.toml').read_text())
        unsafe = 'note = """\n[mcp_servers.workbench]\nkeep\n[x]\n"""\n'
        (home/'config.toml').write_text(unsafe)
        self.assertRaisesRegex(ValueError, 'Refusing to write', run, module, argv)
        self.assertEqual((home/'config.toml').read_text(), unsafe)
        self.assertEqual((home/'AGENTS.md').read_text().count(module.START),1)
        self.assert_check(module,argv[2:],0,'')
        router.write_text(router.read_text().replace(module.END,'an edit\n'+module.END))
        edited=router.read_text()
        self.assert_check(module,argv[2:],1,'managed block is stale: run configure_codex.py --apply')
        self.assertEqual(router.read_text(),edited)

    def assert_check(self, module: ModuleType, options: list[str], code: int, message: str) -> None:
        error=io.StringIO()
        argv = ['configure_codex', '--check', *options]
        with patch('sys.argv', argv), redirect_stdout(io.StringIO()), redirect_stderr(error):
            self.assertEqual(module.main(),code)
        self.assertIn(message,error.getvalue())

    def test_onboarding_freeze_blocks_divergent_writes_and_preserves_data(self) -> None:
        module = script('prepare_onboarding')
        out = self.root / 'handoff'
        kept = {'project_id': 'app', 'kind': 'memory', 'title': 'Context', 'content': 'Preserve this'}
        self.store.save_document(kept, 'writer')
        argv = ['prepare', '--database', str(self.path), '--output', str(out)]
        run(module, argv)
        with self.assertRaises(Problem):
            self.store.create_task({'project_id': 'app', 'title': 'Divergent local work'}, 'agent')
        self.assertEqual(len(Store(self.path).list_documents({})),1)
        manifest=json.loads((out/'manifest.json').read_text())
        self.assertEqual(hashlib.sha256((out/'workbench.db').read_bytes()).hexdigest(),manifest['sha256'])
        self.assertEqual(manifest['counts']['memories'],1)
        restored=Store(out/'workbench.db')
        self.assertEqual(restored.save_project({'id':'app','name':'Restored app'},'worker')['name'],'Restored app')

    def test_bench_376_bench_412_import_retries_after_line_moves_conflicts_and_cutover(self) -> None:
        module = script('import_knowledge')
        root = self.root / 'app'
        root.mkdir()
        path_hash = hashlib.sha256(f'{root}:TODO.md'.encode()).hexdigest()
        key = f'repo-task:{path_hash}:2:9903e39e77f94589'
        self.store.create_task({'project_id': 'app', 'title': 'Old', 'idempotency_key': key}, 'agent')
        (root / 'README.md').write_text('# App\n')
        inventory = self.root / 'inventory.json'
        inventory.write_text(json.dumps({'projects': [{'key': 'app', 'name': 'App', 'path': str(root)}]}))
        report = self.root / 'report.json'
        argv=['import_knowledge','--apply','--database',str(self.path),'--inventory',str(inventory),'--report',str(report)]
        for heading in ('# TODO\n', '# TODO\n\nMoved\n'):
            (root / 'TODO.md').write_text(heading + '- [ ] Do the next thing\n' * 2 + '- [x] Prior work\n')
            run(module, argv)
        self.assertEqual((len(self.store.list_documents({})), len(self.store.listing({}))), (2, 3))
        self.assertEqual({t['status'] for t in self.store.listing({})},{'ready','needs_spec','done'})
        (root / 'TODO.md').write_text('New local edit')
        cutover_argv = ['cutover', '--apply', '--url', 'https://workbench.example', '--manifest', str(report)]
        with patch('sys.argv', cutover_argv), self.assertRaises(SystemExit):
            script('cutover_sources').main()
        self.assertEqual((root/'TODO.md').read_text(),'New local edit')
        documents = [self.store.document_detail(d['id']) for d in self.store.list_documents({})]
        original = next(d for d in documents if d['title'].endswith('TODO.md'))
        (root / 'TODO.md').write_text(original['content'])
        cutover = script('cutover_sources')
        with patch.dict(os.environ), patch.multiple(cutover, ROOT=self.root, request=lambda *_: original):
            run(cutover, cutover_argv)
        pointer = (root / 'TODO.md').read_text()
        self.assertIn(original['id'], pointer)
        for text in (pointer, pointer + '\nA later note\n'):
            (root / 'TODO.md').write_text(text)
            with self.subTest(text=text):
                run(module, argv)
                self.assertEqual(self.store.document_detail(original['id']), original)
                self.assertEqual([s['path'] for s in json.loads(report.read_text())['skipped']], ['TODO.md'])
