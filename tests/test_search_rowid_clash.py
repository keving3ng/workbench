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
        self.old_index_write(event_id, body)
        return event_id

    def old_process_rewrite(self, event_id: int, body: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE events SET body=? WHERE id=?', (body, event_id))
        self.old_index_write(event_id, body)

    def old_index_write(self, event_id: int, body: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(OLD_DELETE, ('comments', f'comment:{event_id}'))
            db.execute(OLD_INSERT, ('comments', f'comment:{event_id}', 'app', self.task['id'], '', '', 'old', 1.0,
                                    'Ticket', body))

    def found(self, store: Store, query: str) -> list[str]:
        return [item['id'] for item in store.search_content({'q': query})['items']]

    def saved_comment_bodies(self) -> list[str]:
        with closing(sqlite3.connect(self.path)) as db:
            return [row[0] for row in db.execute(
                "SELECT body FROM events WHERE kind='comment' AND task_id=? ORDER BY id", (self.task['id'],))]

    def test_old_then_new_then_old_then_new_keeps_every_write(self) -> None:
        self.store.comment(self.task['id'], {'body': 'roundone'}, 'agent')
        self.old_process_comment('roundtwo')
        self.store.comment(self.task['id'], {'body': 'roundthree'}, 'agent')
        self.old_process_comment('roundfour')
        self.store.comment(self.task['id'], {'body': 'roundfive'}, 'agent')
        self.assertEqual(self.saved_comment_bodies(),
                         ['roundone', 'roundtwo', 'roundthree', 'roundfour', 'roundfive'])
        for word in ('roundone', 'roundthree', 'roundfive'):
            self.assertEqual(len(self.found(self.store, word)), 1, word)

    def test_old_process_write_while_the_new_store_is_open_is_not_lost(self) -> None:
        open_store = Store(self.path)
        self.old_process_comment('oldwhileopen')
        self.store.comment(self.task['id'], {'body': 'newwhileopen'}, 'agent')
        self.assertIn('oldwhileopen', self.saved_comment_bodies())
        self.assertIn('newwhileopen', self.saved_comment_bodies())
        self.assertEqual(len(self.found(open_store, 'oldwhileopen')), 1)

    def test_rewrite_by_old_process_replaces_the_new_copy_on_the_next_new_write(self) -> None:
        comment = self.store.comment(self.task['id'], {'body': 'beforerollback'}, 'agent')
        event_id = int(comment['id'])
        self.old_process_rewrite(event_id, 'afterrollback')
        with closing(sqlite3.connect(self.path)) as db, db:
            search_index.index_search_item(db, 'comments', f'comment:{event_id}', 'app', self.task['id'], '',
                                           '', 'agent', 1.0, 'Ticket', 'newagain')
        self.assertEqual(self.found(self.store, 'afterrollback'), [])
        self.assertEqual(len(self.found(self.store, 'newagain')), 1)

    def test_old_process_task_without_a_key_is_replaced_when_the_new_process_updates_it(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Ticket', 'result': 'oldtaskbody'}, 'human')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM search_index_keys WHERE kind=? AND entity_id=?', ('tasks', task['id']))
            db.execute(OLD_DELETE, ('tasks', task['id']))
            db.execute(OLD_INSERT, ('tasks', task['id'], 'app', task['id'], '', '', 'old', 1.0, 'Ticket',
                                    'oldtaskbody'))
        self.store.update_task(task['id'], {'result': 'newtaskbody', 'version': task['version']}, 'human',
                              '', authenticated=True)
        self.assertEqual(self.found(self.store, 'oldtaskbody'), [])
        self.assertEqual(len(self.found(self.store, 'newtaskbody')), 1)

    def test_old_unreleased_key_table_shape_is_replaced_on_open(self) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TABLE search_index_keys')
            db.execute('CREATE TABLE search_index_keys (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, '
                       'entity_id TEXT NOT NULL, UNIQUE(kind, entity_id))')
        reopened = Store(self.path)
        reopened.comment(self.task['id'], {'body': 'shapecheck'}, 'agent')
        self.assertEqual(len(self.found(reopened, 'shapecheck')), 1)
        with closing(sqlite3.connect(self.path)) as db:
            columns = [row[1] for row in db.execute('PRAGMA table_info(search_index_keys)')]
        self.assertEqual(columns, ['kind', 'entity_id', 'fts_rowid'])
