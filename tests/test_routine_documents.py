import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store


class RoutineDocuments(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def ticket(self, title: str, labels: list[str]) -> dict:
        return self.store.create_task(
            {'project_id':'app','title':title,'status':'ready','work_type':'proposal','labels':labels},
            'human',
        )

    def submit(self, task: dict, kind: str, actor: str = 'writer', **kwargs) -> dict:
        doc=self.store.save_document(
            {'task_id':task['id'],'title':'Caching options','content':'# Options\nUse local storage.','kind':kind},
            'writer',
        )
        return self.store.review_document(
            doc['id'],
            {'version':doc['version'],'revision':doc['revision'],'action':'submit',**kwargs},
            actor,
        )

    def test_bench_255_routine_publishes_and_only_unset_or_false_goes_to_review(self) -> None:
        cases=[
            ('routine true', {'routine':True}, 'published', 'ready'),
            ('routine unset', {}, 'in_review', 'review'),
            ('routine false', {'routine':False}, 'in_review', 'review'),
        ]
        for name,extra,status,task_status in cases:
            with self.subTest(case=name):
                task=self.ticket(f'Investigate {name}', [])
                submitted=self.submit(task,'proposal',**extra)
                self.assertEqual(submitted['status'],status)
                self.assertEqual(self.store.detail(task['id'])['status'],task_status)

    def test_bench_255_routine_is_refused_with_a_decision_or_a_non_boolean(self) -> None:
        task=self.ticket('Investigate refusals', [])
        cases=[
            {'routine':True,'decision':{'actions':['approve','reject']}},
            {'routine':'yes'},
            {'routine':1},
        ]
        for extra in cases:
            with self.subTest(extra=extra), self.assertRaises(Problem):
                self.submit(task,'proposal',**extra)

    def test_bench_255_only_plain_research_or_proposal_is_routine(self) -> None:
        cases=[
            ('document kind', self.ticket('Investigate kind', []), 'document', 'in_review'),
            ('security ticket', self.ticket('Investigate tokens', ['security']), 'proposal', 'in_review'),
            ('held label', self.ticket('Investigate payouts', ['design-choice']), 'proposal', 'in_review'),
            ('not the author', self.ticket('Investigate authors', []), 'proposal', 'in_review'),
        ]
        for name,task,kind,status in cases:
            with self.subTest(case=name):
                actor='other-agent' if name=='not the author' else 'writer'
                submitted=self.submit(task,kind,actor,routine=True)
                self.assertEqual(submitted['status'],status)
                self.assertEqual(self.store.detail(task['id'])['status'],'review')


if __name__ == '__main__':
    unittest.main()
