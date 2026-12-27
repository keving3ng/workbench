import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workbench.digest import plain_text
from workbench.store import BLOCK_EDGE_BACKFILL_ENV, Store


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'workbench.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def task(self, title: str, **data: object) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, **data}, 'human')


class ChangeMarkerBench106(StoreCase):
    def test_marker_is_stable_until_a_write_with_or_without_an_event_moves_it(self) -> None:
        task = self.task('Work', status='ready')
        plan = self.store.save_milestone({'project_id': 'app', 'title': 'Launch', 'outcome': 'Ship it'}, 'human')
        writes = {
            'create': lambda: self.task('New'),
            'rename': lambda: self.store.update_task(task['id'], {'version': 1, 'title': 'Renamed'}, 'human', ''),
            'milestone': lambda: self.store.save_milestone({'title': 'v2', 'version': 1}, 'human', plan['id']),
        }
        for name, write in writes.items():
            with self.subTest(write=name):
                before = self.store.change_marker()
                self.assertEqual(self.store.change_marker(), before)
                write()
                self.assertNotEqual(self.store.change_marker(), before)


class PublishedEditResetsToDraft(StoreCase):
    def test_bench_260_saving_a_new_version_of_a_published_document_resets_it_to_draft(self) -> None:
        data = {'project_id': 'app', 'title': 'Runbook', 'content': 'v1', 'kind': 'document'}
        first = self.store.save_document(data, 'writer')
        self.assertEqual(first['status'], 'published')
        edit = {'title': 'Runbook', 'content': 'v2', 'kind': 'document', 'version': first['version']}
        self.assertEqual(self.store.save_document(edit, 'writer', key=first['id'])['status'], 'draft')


class DigestText(unittest.TestCase):
    def test_bench_263_bidi_override_is_removed_from_digest_text(self) -> None:
        self.assertNotIn('\u202e', plain_text('Approve\u202e lmth'))

    def test_bench_263_at_sign_is_escaped_so_a_mention_does_not_ping(self) -> None:
        self.assertEqual(plain_text('@kevin please approve'), '\\@kevin please approve')


class BackfillRespectsParentEdges(StoreCase):
    def test_bench_261_backfill_does_not_make_a_parent_wait_on_its_own_subtask(self) -> None:
        parent = self.task('Parent')
        child = self.task('Child', parent_id=parent['id'])
        with sqlite3.connect(self.path) as db:
            blocker = ('{"cause":"external_system","reason":"x",'
                       f'"resolution":{{"owner":"agent","action":"wait","task_id":"{parent["id"]}"}}}}')
            db.execute("UPDATE tasks SET status='blocked', blocker=? WHERE id=?", (blocker, child['id']))
        with mock.patch.dict(os.environ, {BLOCK_EDGE_BACKFILL_ENV: '1'}):
            reopened = Store(self.path)
        self.assertEqual(reopened.detail(child['id'])['depends_on'], [])


class ReleaseMatchesOnlyTheNamedTask(StoreCase):
    def test_bench_262_finishing_a_ticket_does_not_release_a_block_that_names_a_longer_id(self) -> None:
        finished = self.task('Ten', status='ready')
        blocker = {'cause': 'dependency', 'reason': f"Waiting on {finished['id']}0 schema change",
                   'resolution': {'owner': 'dependency_owner', 'action': 'Wait', 'task_id': ''}}
        waiting = self.task('Waiting', status='blocked', blocker=blocker)
        done = {'version': self.store.detail(finished['id'])['version'], 'status': 'done',
                'result': 'Finished with evidence', 'retroactive_reason': 'test'}
        self.store.update_task(finished['id'], done, 'human', '')
        self.assertEqual(self.store.detail(waiting['id'])['status'], 'blocked')


if __name__ == '__main__':
    unittest.main()
