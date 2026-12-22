import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from workbench.statuses import LEGACY_NEEDS_SPEC
from workbench.store import Store

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/reindex_search.py'


def records(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return [line for line in db.iterdump() if 'search_index' not in line]


class ReindexSearchBenchSuspect(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.original = Path(self.directory.name) / 'test.db'
        store = Store(self.original)
        store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.closed = store.create_task({'project_id': 'app', 'title': 'Closed ticket', 'status': 'ready'}, 'human')
        store.create_task({'project_id': 'app', 'title': 'Open ticket', 'description': 'Still open'}, 'human')
        claim = store.claim({}, 'agent', self.closed['id'])
        store.next_task({'project_id': 'app', 'complete_current': {
            'id': self.closed['id'], 'claim_token': claim['claim_token'], 'version': claim['version'],
            'result': 'Shipped the zebrafinding fix'}}, 'agent')
        with closing(sqlite3.connect(self.original)) as db, db:
            db.execute("UPDATE search_index SET body='' WHERE kind='tasks' AND entity_id=?", (self.closed['id'],))
            db.execute("UPDATE tasks SET status=? WHERE id='APP-2'", (LEGACY_NEEDS_SPEC,))
        self.copy = Path(self.directory.name) / 'copy.db'
        shutil.copy(self.original, self.copy)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def run_script(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), str(self.copy), *arguments],
                              capture_output=True, text=True, check=False)

    def found(self, query: str) -> list[str]:
        return [item['id'] for item in Store(self.copy).search_content({'q': query})['items']]

    def test_bench_suspect_closed_results_become_searchable_and_records_stay_unchanged(self) -> None:
        before = records(self.copy)
        checked = self.run_script('--check')
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(checked.stdout.strip(), f"1 stale task search entries: {self.closed['id']}")
        self.assertEqual(records(self.copy), before)
        rebuilt = self.run_script()
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr)
        self.assertIn('1 stale task entries fixed, 0 still stale', rebuilt.stdout)
        self.assertEqual(records(self.copy), before)
        self.assertEqual(self.found('zebrafinding'), [self.closed['id']])
        self.assertEqual(self.found('Still open'), ['APP-2'])


if __name__ == '__main__':
    unittest.main()
