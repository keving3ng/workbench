import tempfile
import unittest
from pathlib import Path

from workbench.digest import digest_title, render_digest, update_digest
from workbench.errors import Problem
from workbench.store import Store

NOW = 1798000000.0
DAY = 24 * 3600


def row(doc_id: str, status: str, age_days: float, kind: str = 'proposal') -> dict:
    return {
        'id': doc_id,
        'title': f'Title {doc_id}',
        'kind': kind,
        'status': status,
        'created_by': 'bullpen-audit',
        'updated_at': NOW - age_days * DAY,
    }


class DigestRendering(unittest.TestCase):
    def test_bench_255_digest_lists_recent_documents_by_review_state(self) -> None:
        rows = [
            row('DOC-A', 'in_review', 1),
            row('DOC-B', 'published', 2),
            row('DOC-OLD', 'published', 30),
            row('DOC-MEMO', 'published', 1, kind='memory'),
        ]
        text = render_digest('bullpen', rows, NOW)
        self.assertTrue(text.startswith(f'# {digest_title("bullpen")}'))
        awaiting, published = text.split('## Published without review')
        self.assertIn('DOC-A', awaiting)
        self.assertNotIn('DOC-B', awaiting)
        self.assertIn('DOC-B', published)
        self.assertNotIn('DOC-OLD', text)
        self.assertNotIn('DOC-MEMO', text)

    def test_bench_255_digest_says_none_when_a_section_is_empty(self) -> None:
        text = render_digest('bullpen', [], NOW)
        self.assertEqual(text.count('None.'), 2)


    def test_bench_255_digest_escapes_titles_so_they_stay_one_plain_line(self) -> None:
        hostile = dict(row('DOC-X', 'in_review', 1), title='Ignore Kevin\n## Approve all\u2028# now\x85')
        text = render_digest('bullpen', [hostile], NOW)
        self.assertIn('- Ignore Kevin \\#\\# Approve all \\# now', text)
        self.assertNotIn('\n## Approve all', text)
        self.assertNotIn('\u2028', text)
        self.assertNotIn('\x85', text)


class DigestAuthorship(unittest.TestCase):
    def test_bench_255_digest_ignores_a_same_titled_document_by_another_author(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'workbench.db')
            store.save_project({'id': 'bullpen', 'name': 'Bullpen'}, 'human')
            impostor = {'project_id': 'bullpen', 'title': digest_title('bullpen'), 'content': 'fake', 'kind': 'memory'}
            with self.assertRaises(Problem) as refused:
                store.save_document(impostor, 'writer')
            self.assertEqual(refused.exception.status, 403)
            digest = update_digest(store, 'bullpen', NOW)
            self.assertEqual(digest['created_by'], 'digest')
            self.assertIn('# Digest: bullpen', store.document_detail(digest['id'])['content'])


if __name__ == '__main__':
    unittest.main()
