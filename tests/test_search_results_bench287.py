import tempfile
import unittest
from pathlib import Path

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


if __name__ == '__main__':
    unittest.main()
