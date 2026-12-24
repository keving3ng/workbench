import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from workbench import search_index
from workbench.store import Store

OLD_DELETE = 'DELETE FROM search_index WHERE kind=? AND entity_id=?'
OLD_INSERT = ('INSERT INTO search_index(kind,entity_id,project_id,task_id,document_id,doc_kind,author,created_at,'
              'title,body) VALUES(?,?,?,?,?,?,?,?,?,?)')


class SearchRowidClash(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'workbench.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.task = self.store.create_task({'project_id': 'app', 'title': 'Ticket'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def old_process_comment(self, body: str) -> int:
        with closing(sqlite3.connect(self.path)) as db, db:
            event_id = db.execute(
                "INSERT INTO events(task_id,project_id,kind,actor,body,created_at) VALUES(?,'app','comment','old',?,1)",
                (self.task['id'], body),
            ).lastrowid
            db.execute(OLD_DELETE, ('comments', f'comment:{event_id}'))
            db.execute(OLD_INSERT, ('comments', f'comment:{event_id}', 'app', self.task['id'], '', '', 'old', 1.0,
                                    'Ticket', body))
        return event_id

    def old_process_rewrite(self, event_id: int, body: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE events SET body=? WHERE id=?', (body, event_id))
            db.execute(OLD_DELETE, ('comments', f'comment:{event_id}'))
            db.execute(OLD_INSERT, ('comments', f'comment:{event_id}', 'app', self.task['id'], '', '', 'old', 1.0,
                                    'Ticket', body))

    def found(self, store: Store, query: str) -> list[str]:
        return [item['id'] for item in store.search_content({'q': query})['items']]

    def saved_comment_bodies(self) -> list[str]:
        with closing(sqlite3.connect(self.path)) as db:
            return [row[0] for row in db.execute(
                "SELECT body FROM events WHERE kind='comment' AND task_id=? ORDER BY id", (self.task['id'],))]

    def test_new_write_after_an_old_write_saves_both_comments(self) -> None:
        self.store.comment(self.task['id'], {'body': 'newfirst'}, 'agent')
        self.old_process_comment('oldwrite')
        self.store.comment(self.task['id'], {'body': 'newsecond'}, 'agent')
        self.assertEqual(self.saved_comment_bodies(), ['newfirst', 'oldwrite', 'newsecond'])
        self.assertEqual(len(self.found(self.store, 'newsecond')), 1)

    def test_old_then_new_then_old_then_new_keeps_every_write(self) -> None:
        first = self.store.comment(self.task['id'], {'body': 'roundone'}, 'agent')
        self.old_process_comment('roundtwo')
        self.store.comment(self.task['id'], {'body': 'roundthree'}, 'agent')
        self.old_process_comment('roundfour')
        self.store.comment(self.task['id'], {'body': 'roundfive'}, 'agent')
        self.assertEqual(self.saved_comment_bodies(),
                         ['roundone', 'roundtwo', 'roundthree', 'roundfour', 'roundfive'])
        self.assertIsNotNone(first['id'])
        for word in ('roundone', 'roundthree', 'roundfive'):
            self.assertEqual(len(self.found(self.store, word)), 1, word)

    def test_old_process_write_while_the_new_store_is_open_is_not_lost(self) -> None:
        open_store = Store(self.path)
        event_id = self.old_process_comment('oldwhileopen')
        self.store.comment(self.task['id'], {'body': 'newwhileopen'}, 'agent')
        self.assertIn('oldwhileopen', self.saved_comment_bodies())
        self.assertIn('newwhileopen', self.saved_comment_bodies())
        self.assertEqual(len(self.found(open_store, 'oldwhileopen')), 1)
        self.assertGreater(event_id, 0)

    def test_rewrite_by_old_process_replaces_the_new_copy_on_the_next_new_write(self) -> None:
        comment = self.store.comment(self.task['id'], {'body': 'beforerollback'}, 'agent')
        event_id = int(comment['id'])
        self.old_process_rewrite(event_id, 'afterrollback')
        with closing(sqlite3.connect(self.path)) as db, db:
            search_index.index_search_item(db, 'comments', f'comment:{event_id}', 'app', self.task['id'], '',
                                           '', 'agent', 1.0, 'Ticket', 'newagain')
        self.assertEqual(self.found(self.store, 'afterrollback'), [])
        self.assertEqual(len(self.found(self.store, 'newagain')), 1)

    def test_reopening_after_old_writes_keeps_search_working(self) -> None:
        self.store.comment(self.task['id'], {'body': 'beforereopen'}, 'agent')
        self.old_process_comment('oldbeforereopen')
        reopened = Store(self.path)
        self.assertEqual(len(self.found(reopened, 'oldbeforereopen')), 1)
        self.assertEqual(len(self.found(reopened, 'beforereopen')), 1)
