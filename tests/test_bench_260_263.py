import tempfile
import unittest
from pathlib import Path

from workbench.digest import plain_text
from workbench.store import Store


class PublishedEditResetsToDraft(unittest.TestCase):
    def test_bench_260_saving_a_new_version_of_a_published_document_resets_it_to_draft(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'workbench.db')
            store.save_project({'id': 'app', 'name': 'App'}, 'human')
            first = store.save_document(
                {'project_id': 'app', 'title': 'Runbook', 'content': 'v1', 'kind': 'document'},
                'writer',
            )
            self.assertEqual(first['status'], 'published')
            second = store.save_document(
                {'title': 'Runbook', 'content': 'v2', 'kind': 'document', 'version': first['version']},
                'writer',
                key=first['id'],
            )
            self.assertEqual(second['status'], 'draft')


class DigestText(unittest.TestCase):
    def test_bench_263_bidi_override_is_removed_from_digest_text(self) -> None:
        self.assertNotIn('\u202e', plain_text('Approve\u202e lmth'))

    def test_bench_263_at_sign_is_escaped_so_a_mention_does_not_ping(self) -> None:
        self.assertEqual(plain_text('@kevin please approve'), '\\@kevin please approve')
