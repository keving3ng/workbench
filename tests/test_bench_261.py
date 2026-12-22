import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workbench.store import BLOCK_EDGE_BACKFILL_ENV, Store


class BackfillRespectsParentEdges(unittest.TestCase):
    def test_bench_261_backfill_does_not_make_a_parent_wait_on_its_own_subtask(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'db'
            store = Store(path)
            store.save_project({'id': 'app', 'name': 'App'}, 'human')
            parent = store.create_task({'project_id': 'app', 'title': 'Parent'}, 'human')
            child = store.create_task({'project_id': 'app', 'title': 'Child', 'parent_id': parent['id']}, 'human')
            with sqlite3.connect(path) as db:
                blocker = (
                    '{"cause":"external_system","reason":"x",'
                    f'"resolution":{{"owner":"agent","action":"wait","task_id":"{parent["id"]}"}}}}'
                )
                db.execute("UPDATE tasks SET status='blocked', blocker=? WHERE id=?", (blocker, child['id']))
            with mock.patch.dict(os.environ, {BLOCK_EDGE_BACKFILL_ENV: '1'}):
                reopened = Store(path)
            self.assertEqual(reopened.detail(child['id'])['depends_on'], [])
