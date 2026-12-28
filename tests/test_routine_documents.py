import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store


class RoutineDocuments(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')

    def ticket(self, title: str, labels: list[str], **values: object) -> dict:
        data = {'project_id':'app','title':title,'status':'ready','work_type':'proposal','labels':labels, **values}
        return self.store.create_task(data, 'human')

    def submit(self, task: dict, kind: str, actor: str = 'writer', **kwargs) -> dict:
        fields = {'task_id':task['id'],'title':'Caching options','content':'# Options\nUse local storage.','kind':kind}
        doc=self.store.save_document(fields, 'writer')
        data = {'version':doc['version'],'revision':doc['revision'],'action':'submit',**kwargs}
        return self.store.review_document(doc['id'], data, actor)

    def test_bench_255_bench_382_routine_publishes_and_leaves_a_wait_on_kevin_or_a_spec(self) -> None:
        def blocked(owner: str) -> dict:
            resolution = {'owner': owner, 'action': 'Add', 'user_action': '' if owner=='agent' else 'Add'}
            return {'status': 'blocked', 'blocker': {'cause': 'user_input', 'reason': 'DNS', 'resolution': resolution}}
        cases=[
            ('routine true', {}, {'routine':True}, 'published', 'ready'),
            ('routine unset', {}, {}, 'in_review', 'review'),
            ('routine false', {}, {'routine':False}, 'in_review', 'review'),
            ('needs a spec', {'status':'needs_spec'}, {'routine':True}, 'published', 'needs_spec'),
            ('waits on the user', blocked('user'), {'routine':True}, 'published', 'blocked'),
            ('waits on an agent', blocked('agent'), {'routine':True}, 'published', 'ready'),
        ]
        for name,values,extra,status,task_status in cases:
            with self.subTest(case=name):
                task=self.ticket(f'Investigate {name}', [], **values)
                submitted=self.submit(task,'proposal',**extra)
                self.assertEqual(submitted['status'],status)
                after=self.store.detail(task['id'])
                kept=task['blocker'] if task_status=='blocked' else None
                self.assertEqual((after['status'], after['blocker']),(task_status, kept))

    def test_bench_255_routine_is_refused_with_a_decision_or_a_non_boolean(self) -> None:
        task=self.ticket('Investigate refusals', [])
        cases=[{'routine':True,'decision':{'actions':['approve','reject']}}, {'routine':'yes'}, {'routine':1}]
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
                submitted=self.submit(task,kind,'other-agent' if name=='not the author' else 'writer',routine=True)
                self.assertEqual(submitted['status'],status)
                self.assertEqual(self.store.detail(task['id'])['status'],'review')


class DocumentsSentToKevin(unittest.TestCase):
    def setUp(self) -> None:
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store=Store(Path(self.directory.name)/'workbench.db')
        self.store.save_project({'id':'app','name':'App'},'human')

    def asked_about(self, kind: str) -> tuple[str, dict]:
        task=self.store.create_task({'project_id':'app','title':'Spend money','status':'ready'},'human')
        claimed=self.store.claim({},'writer',task['id'])
        self.store.update_task(
            task['id'],
            {'version':claimed['version'],'status':'review','review_reason':'decision','reason':'Spend?','result':'r'},
            'writer',
            claimed['claim_token'],
        )
        doc=self.store.save_document({'task_id':task['id'],'title':'Plan','content':'v1','kind':kind},'writer')
        return task['id'], self.act(doc, 'submit')

    def act(self, doc: dict, action: str, actor: str = 'writer', **extra: object) -> dict:
        data={'version':doc['version'],'revision':doc['revision'],'action':action,**extra}
        return self.store.review_document(doc['id'],data,actor,human=actor=='human')

    def revise(self, doc: dict, content: str, **changes: str) -> dict:
        current=self.store.document_detail(doc['id'])
        data={'version':current['version'],'content':content,**changes}
        return self.store.save_document(data,'writer',doc['id'])

    def test_bench_392_no_revision_of_a_document_sent_to_kevin_is_published_without_him(self) -> None:
        cases=[
            ('undecided', None, {}),
            ('approved', 'approve', {}),
            ('changes requested', 'request_changes', {'feedback':'f'}),
            ('rejected', 'reject', {'feedback':'f'}),
        ]
        for name,decision,extra in cases:
            with self.subTest(case=name):
                task_id,sent=self.asked_about('research')
                draft=self.revise(sent,'v2')
                if decision:
                    self.act({**draft,'revision':sent['revision']},decision,'human',**extra)
                    self.revise(sent,'v3')
                current=self.store.document_detail(sent['id'])
                waiting=self.store.detail(task_id)['status']
                with self.assertRaisesRegex(Problem,'without routine'):
                    self.act(current,'submit',routine=True)
                self.assertNotEqual(self.store.document_detail(sent['id'])['status'],'published')
                self.assertEqual(self.store.detail(task_id)['status'],waiting)
                self.assertEqual(self.act(current,'submit')['status'],'in_review')

    def test_bench_392_publish_cannot_replace_a_document_sent_to_kevin(self) -> None:
        doc=self.store.save_document({'project_id':'app','title':'Notes','content':'v1','kind':'document'},'writer')
        sent=self.act(self.revise(doc,'v2'),'submit')
        draft=self.revise(sent,'v3')
        with self.assertRaisesRegex(Problem,'without routine'):
            self.act(draft,'publish')
        self.assertEqual(self.act(draft,'publish','human')['status'],'published')
        self.assertEqual(self.revise(draft,'v4',kind='memory')['status'],'draft')

    def test_bench_392_a_routine_document_can_be_revised_and_published_again(self) -> None:
        doc=self.store.save_document({'project_id':'app','title':'Findings','content':'v1','kind':'research'},'writer')
        published=self.act(doc,'submit',routine=True)
        self.assertEqual(self.act(self.revise(published,'v2'),'submit',routine=True)['status'],'published')

    def test_bench_392_the_review_card_keeps_the_kind_kevin_was_sent(self) -> None:
        _,sent=self.asked_about('proposal')
        self.revise(sent,'v2',kind='memory')
        shown=self.store.review_queue()[0]['documents']
        self.assertEqual([(d['kind'],d['revision']) for d in shown],[('proposal',1)])
