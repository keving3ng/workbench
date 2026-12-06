import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from workbench.discovery import discover,migration_task
from workbench.store import Store

class Discovery(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.root=Path(self.directory.name)/'code'
        self.root.mkdir()
    def tearDown(self):self.directory.cleanup()
    def file(self,name,body=''):
        path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(body);return path

    def test_discovers_nested_and_nongit_projects_but_not_packages_or_data(self):
        (self.root/'main/.git').mkdir(parents=True)
        self.file('main/package.json','{}')
        self.file('main/frontend/package.json','{}')
        (self.root/'brokeraide/merlin/.git').mkdir(parents=True)
        self.file('brokeraide/merlin/Dockerfile','FROM python:3.13')
        self.file('device/src/run.py','pass')
        self.file('device/README.md','# Device')
        self.file('device/local/private.py','secret fixture excluded')
        self.file('scratch/main.py','pass')
        self.file('main/node_modules/not-a-project/package.json','{}')
        with patch('workbench.discovery.git',return_value=''):
            projects=discover(self.root)['projects']
        self.assertEqual({p['relative_path'] for p in projects},{'main','brokeraide/merlin','device','scratch'})
        self.assertIn('frontend/package.json',next(p for p in projects if p['relative_path']=='main')['evidence'])

    def test_groups_git_worktrees_and_omits_embedded_credential_urls(self):
        (self.root/'main/.git').mkdir(parents=True)
        self.file('main/package.json','{}')
        self.file('qa/.git','gitdir: main/.git/worktrees/qa')
        self.file('qa/package.json','{}')
        def git(path,*args):
            if args==('rev-parse','--git-common-dir'):return str(self.root/'main/.git')
            return 'https://credential@example.com/private/repo.git'
        with patch('workbench.discovery.git',side_effect=git):catalog=discover(self.root)
        self.assertEqual(len(catalog['projects']),1)
        self.assertEqual(catalog['projects'][0]['relative_path'],'main')
        self.assertEqual(catalog['projects'][0]['repo_url'],'')
        self.assertEqual(catalog['aliases'][0]['canonical'],'main')

    def test_migration_scope_respects_external_host_and_legacy_projects(self):
        self.file('matchamap/.git','fixture')
        self.file('matchamap/backend/wrangler.toml','name="map"')
        self.file('brokeraide/merlin/.git','fixture')
        self.file('brokeraide/merlin/Dockerfile','FROM python:3.13')
        with patch('workbench.discovery.git',return_value=''):catalog=discover(self.root)
        tasks={p['relative_path']:migration_task(p) for p in catalog['projects']}
        self.assertEqual(tasks['matchamap']['status'],'ready')
        self.assertIn('Do not move it to the NAS',tasks['matchamap']['description'])
        self.assertEqual(tasks['brokeraide/merlin']['status'],'needs_spec')
        self.assertIn('legacy/archived',tasks['brokeraide/merlin']['description'])
        self.assertIn('job_id',tasks['matchamap']['acceptance'])

    def test_offline_import_is_idempotent_and_preserves_project_edits(self):
        self.file('app/package.json','{}')
        self.file('unused/package.json','{}')
        self.file('localtool/main.py','pass')
        import importlib.util
        spec=importlib.util.spec_from_file_location('catalog',Path(__file__).resolve().parents[1]/'scripts/catalog.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        database=Path(self.directory.name)/'data/workbench.db'
        policy=Path(self.directory.name)/'policy.json'
        policy.write_text(json.dumps({'schema_version':1,'default':'exclude','projects':{'app':{'migration':True},'localtool':{'migration':False}}}))
        argv=['catalog','--root',str(self.root),'--apply','--migration-tasks','--database',str(database),'--policy',str(policy)]
        with patch('sys.argv',argv),redirect_stdout(io.StringIO()):module.main()
        store=Store(database)
        project=store.projects()[0]
        store.save_project({'name':'My custom project name'},'human',project['id'])
        with patch('sys.argv',argv),redirect_stdout(io.StringIO()):module.main()
        self.assertEqual(len(store.projects()),2)
        self.assertEqual(len(store.listing({})),1)
        self.assertEqual(store.projects()[0]['name'],'My custom project name')

if __name__=='__main__':unittest.main()
