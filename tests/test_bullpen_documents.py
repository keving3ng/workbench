import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store


class BullpenDocumentOwnership(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def document(self, author: str) -> dict:
        return self.store.save_document(
            {'project_id':'app','title':f'{author} notes','content':'# Notes','kind':'proposal'},
            author,
        )

    def edit(self, doc: dict, actor: str) -> dict:
        return self.store.save_document(
            {'project_id':'app','title':doc['title'],'content':'# Revised','kind':'proposal','version':doc['version']},
            actor,
            doc['id'],
        )

    def test_bench_255_bullpen_edits_only_documents_it_created(self) -> None:
        own=self.document('bullpen-audit')
        other=self.document('writer')
        self.assertEqual(self.edit(own,'bullpen-audit')['content'],'# Revised')
        for actor in ['bullpen-audit', 'bullpen', 'Bullpen-Audit', ' BULLPEN ']:
            with self.subTest(actor=actor), self.assertRaises(Problem) as refused:
                self.edit(other,actor)
            self.assertEqual(refused.exception.status,403)

    def test_bench_255_bullpen_cannot_submit_or_approve_others_documents(self) -> None:
        other=self.document('writer')
        with self.assertRaises(Problem) as submitted:
            self.store.review_document(
                other['id'],{'version':other['version'],'revision':other['revision'],'action':'submit'},'bullpen-proposals'
            )
        self.assertEqual(submitted.exception.status,403)
        with self.assertRaises(Problem):
            self.store.review_document(
                other['id'],{'version':other['version'],'revision':other['revision'],'action':'approve'},'bullpen-proposals'
            )


if __name__=='__main__':
    unittest.main()
