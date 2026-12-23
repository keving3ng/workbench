import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from workbench.search_repair import repair_search_index_at_startup
from workbench.store import Store


class SearchResultsBench287(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'test.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def test_bench_287_literal_bracket_in_body_keeps_the_title_highlight(self) -> None:
        self.store.create_task({'project_id': 'app', 'title': 'walrus title', 'description': '- [ ] box'}, 'human')
        self.assertEqual(self.store.search_content({'q': 'walrus'})['items'][0]['snippet'], '[walrus] title')

    def test_bench_288_search_author_is_the_original_author(self) -> None:
        document = self.store.save_document(
            {'project_id': 'app', 'title': 'Notes', 'content': 'walrus', 'kind': 'memory'}, 'alice')
        self.store.save_document({'version': document['version'], 'content': 'walrus two'}, 'bob', document['id'])
        self.assertEqual(self.store.search_content({'q': 'walrus'})['items'][0]['author'], 'alice')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE search_index SET author='bob' WHERE entity_id=?", (document['id'],))
        repair_search_index_at_startup(self.store)
        self.assertEqual(self.store.search_content({'q': 'walrus'})['items'][0]['author'], 'alice')


if __name__ == '__main__':
    unittest.main()
