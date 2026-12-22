import unittest

from workbench.digest import digest_title, render_digest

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


if __name__ == '__main__':
    unittest.main()
