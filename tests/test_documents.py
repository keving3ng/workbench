import itertools
import sqlite3
import unittest

import test_store_regressions

from workbench.store import Problem, Store


class DocumentWorkflow(unittest.TestCase):
    def setUp(self) -> None:
        test_store_regressions.StoreCase.setUp(self)
        planned = {'project_id': 'app', 'title': 'Propose caching options', 'status': 'ready', 'work_type': 'planned'}
        self.task = self.store.create_task(planned, 'human')

    def create(self, **kwargs) -> dict:
        return self.store.save_document({'task_id': self.task['id'], 'title': 'Cache proposal',
            'content': '# Recommendation\nUse local storage.', **kwargs}, 'writer')

    def decision(self, doc: dict, action: str, **kwargs) -> dict:
        decided = {'version': doc['version'], 'revision': doc['revision'], 'action': action, **kwargs}
        return self.store.review_document(doc['id'], decided, 'human', human=True)

    def test_work_types_and_pickup_filter(self) -> None:
        asked = {'project_id': 'app', 'title': 'Propose', 'status': 'ready', 'work_type': 'proposal'}
        proposal = self.store.create_task(asked, 'human')
        self.assertEqual(self.task['work_type'],'planned')
        self.assertEqual(self.store.listing({'work_type':'proposal'})[0]['id'],proposal['id'])
        self.assertEqual(self.store.claim({'project_id':'app','work_type':'proposal'},'builder')['id'],proposal['id'])
        with self.assertRaises(Problem):
            self.store.create_task({'project_id': 'app', 'title': 'Invalid', 'work_type': 'other'}, 'human')

    def test_agent_submit_human_changes_and_revised_approval(self) -> None:
        claim=self.store.claim({'project_id':'app'},'writer')
        first = {'task_id': self.task['id'], 'title': 'Cache proposal', 'content': 'First approach'}
        doc = self.store.save_document(first, 'writer', token=claim['claim_token'])
        submitted=self.store.review_document(doc['id'],{'version':doc['version'],'revision':1,'action':'submit'},'writer',claim['claim_token'])
        task=self.store.detail(self.task['id'])
        self.assertEqual(task['status'],'review')
        self.assertFalse(task['claim_active'])
        with self.assertRaises(Problem):
            self.store.claim({'project_id': 'app'}, 'next-worker')
        with self.assertRaises(Problem):
            self.store.review_document(doc['id'],{'version':submitted['version'],'revision':1,'action':'approve'},'writer')
        changed=self.decision(submitted,'request_changes',feedback='Compare storage quotas and alternatives.')
        self.assertEqual(self.store.detail(self.task['id'])['status'],'ready')
        second=self.store.claim({'project_id':'app'},'writer-two')
        revised = self.store.save_document({'version': changed['version'], 'title': doc['title'],
            'content': '## Alternatives\nCompared storage quotas.'}, 'writer-two', doc['id'], second['claim_token'])
        self.assertEqual(revised['revision'],2)
        self.assertEqual(revised['status'],'draft')
        submitted2=self.store.review_document(doc['id'],{'version':revised['version'],'revision':2,'action':'submit'},'writer-two',second['claim_token'])
        with self.assertRaises(Problem):
            self.decision(submitted, 'approve')
        approved=self.decision(submitted2,'approve',feedback='Use this recommendation.')
        self.assertEqual(approved['status'],'approved')
        both = ['## Alternatives\nCompared storage quotas.', 'First approach']
        self.assertEqual([r['content'] for r in approved['revisions']], both)
        self.assertTrue(any(r['action']=='request_changes' and r['revision']==1 for r in approved['reviews']))
        task=self.store.detail(self.task['id'])
        self.assertEqual(task['status'],'review')
        self.store.review_task(task['id'],{'version':task['version'],'action':'approve'},'human',True)

    def test_bench_273_another_agent_cannot_revise_a_document_in_review(self) -> None:
        claim=self.store.claim({'project_id':'app'},'writer')
        proposal = {'task_id': self.task['id'], 'title': 'Cache proposal', 'content': 'First'}
        doc = self.store.save_document(proposal, 'writer', token=claim['claim_token'])
        send = {'version': doc['version'], 'revision': 1, 'action': 'submit'}
        submitted = self.store.review_document(doc['id'], send, 'writer', claim['claim_token'])
        with self.assertRaises(Problem) as refused:
            self.store.save_document({'version': submitted['version'], 'content': 'Other'}, 'other', doc['id'])
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual([len(item['documents']) for item in self.store.review_entries()], [1])
        revised = self.store.save_document({'version': submitted['version'], 'content': 'Second'}, 'writer', doc['id'])
        self.assertEqual((revised['status'], self.store.detail(self.task['id'])['status']), ('draft', 'review'))
        [shown] = self.store.review_entries()[0]['documents']
        self.assertEqual((shown['revision'], shown['newer_draft']), (1, 2))
        self.assertEqual(self.decision(shown, 'approve')['status'], 'draft')
        newest = self.store.document_detail(doc['id'])
        self.store.save_document({'version': newest['version'], 'content': 'Third'}, 'writer', doc['id'])
        task = self.store.detail(self.task['id'])
        closed = self.store.review_task(task['id'], {'version': task['version'], 'action': 'approve'}, 'human', True)
        self.assertEqual((closed['status'], self.store.document_detail(doc['id'])['status']), ('done', 'draft'))
        loose = self.store.save_document({'project_id': 'app', 'title': 'Loose', 'content': 'A'}, 'writer')
        send = {'version': loose['version'], 'revision': 1, 'action': 'submit'}
        change = {'version': self.store.review_document(loose['id'], send, 'writer')['version'], 'content': 'C'}
        with self.subTest('bench_439: ticketless'), self.assertRaisesRegex(Problem, 'only its submitter'):
            self.store.save_document(change, 'other', loose['id'])
        self.assertEqual(self.store.save_document(change, 'writer', loose['id'])['revision'], 2)

    def test_bench_424_ticket_state_shown_and_new_revision_invalidates_approval_and_done_requires_review(self) -> None:
        doc=self.create()
        for result in ('', ' \n', 'Full result'):
            version = self.store.document_detail(doc['id'])['task_version']
            task = self.store.update_task(self.task['id'], {'version': version, 'result': result}, 'human', '')
            shown = self.store.document_detail(doc['id'])
            self.assertEqual((shown['task_version'], shown['task_has_result']), (task['version'], bool(result.strip())))
        with self.assertRaises(Problem):
            task=self.store.detail(self.task['id'])
            self.store.review_task(task['id'],{'version':task['version'],'action':'approve'},'human',True)
        approved=self.decision(self.decision(doc,'submit'),'approve')
        change = {'version': approved['version'], 'title': 'Revised proposal', 'content': 'Different recommendation'}
        revised = self.store.save_document(change, 'writer', doc['id'])
        self.assertEqual(revised['status'],'draft')
        self.assertEqual(self.store.detail(self.task['id'])['status'],'review')
        self.assertEqual(revised['reviews'][-1]['revision'],1)
        with self.assertRaises(Problem):
            self.decision(approved, 'approve')

    def test_bench_260_saving_a_published_document_resets_it_to_draft_except_memory(self) -> None:
        shaped = '## Question\nq\n## Reported from Kevin\n> yes\n## Source\nDOC-1\n## What it means\nm'
        rows = (('document', 'v1', 'draft', False), ('memory', 'v1', 'published', False),
                ('decision', 'v1', 'draft', True), ('decision', shaped, 'draft', False),
                ('decision', shaped.replace('> ', ''), 'draft', True),
                ('decision', shaped + '\n## Reported from Kevin\nmine', 'draft', True))
        for number, (kind, content, expected, templated) in enumerate(rows):
            with self.subTest(kind=kind, content=content):
                doc = self.store.save_document(
                    {'project_id': 'app', 'title': f'General {number}', 'content': content, 'kind': kind}, 'writer', )
                self.assertEqual((doc['status'], 'template' in doc), ('published', templated))
                new = self.store.save_document({'version': doc['version'], 'content': 'v2'}, 'writer', doc['id'])
                self.assertEqual((new['revision'], new['status'], 'template' in new), (2, expected, kind == 'decision'))

    def test_feedback_required_and_claim_fences_document_writes(self) -> None:
        doc=self.create()
        submitted=self.decision(doc,'submit')
        for action in ('request_changes', 'reject'):
            with self.subTest(action=action), self.assertRaises(Problem):
                self.decision(submitted, action)
        changed=self.decision(submitted,'request_changes',feedback='Needs evidence')
        claim=self.store.claim({'project_id':'app'},'writer')
        with self.assertRaises(Problem):
            hijack = {'version': changed['version'], 'title': 'Hijack', 'content': 'Bad'}
            self.store.save_document(hijack, 'other', doc['id'])
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=0 WHERE id=?', (self.task['id'],))
        with self.assertRaises(Problem):
            stale = {'version': changed['version'], 'title': 'Late write', 'content': 'Stale'}
            self.store.save_document(stale, 'writer', doc['id'], claim['claim_token'])

    def test_document_filters(self) -> None:
        doc=self.create()
        self.decision(doc,'submit')
        listing=self.store.list_documents({'project_id':'app','work_type':'planned','status':'in_review','q':'Cache'})
        self.assertEqual(listing[0]['id'],doc['id'])
        self.assertNotIn('content',listing[0])

    def test_bughunt_investigation_closed_by_its_document_is_searchable_by_result(self) -> None:
        asked = {'project_id': 'app', 'title': 'Compare queues', 'status': 'ready', 'work_type': 'research'}
        research = self.store.create_task(asked, 'human')
        claimed = self.store.claim({}, 'writer', research['id'])
        notes = {'task_id': research['id'], 'title': 'Queue notes', 'content': 'Findings', 'kind': 'research'}
        doc = self.store.save_document(notes, 'writer', token=claimed['claim_token'])
        send = {'version': doc['version'], 'revision': doc['revision'], 'action': 'submit'}
        self.store.review_document(doc['id'], send, 'writer', claimed['claim_token'])
        closed = self.store.detail(research['id'])
        self.assertEqual(closed['status'], 'done')
        found = self.store.search_content({'q': closed['result'], 'kind': 'tasks'})['items']
        self.assertEqual([item['id'] for item in found], [research['id']])

    def test_bughunt_task_id_filters_match_task_ids_in_any_case(self) -> None:
        doc = self.create()
        artifact = self.store.save_artifact(
            {'project_id': 'app', 'task_id': self.task['id'], 'document_id': doc['id'], 'filename': 'notes.txt',
             'content_base64': 'aGk='}, 'human', )
        lookups = ((self.store.list_documents, 'task_id', self.task['id'], doc['id']),
            (self.store.list_artifacts, 'task_id', self.task['id'], artifact['id']),
            (self.store.list_artifacts, 'document_id', doc['id'], artifact['id']), )
        for lookup, key, value, expected in lookups:
            with self.subTest(lookup=lookup.__name__, key=key):
                listed = lookup({key: value.lower()})
                self.assertEqual([item['id'] for item in listed], [expected])

    def ask(self, decision: str, doc: dict | None = None) -> dict:
        doc=doc or self.create()
        return self.store.review_document(doc['id'],
            {'version': doc['version'], 'revision': doc['revision'], 'action': 'submit', 'decision': decision},
            'writer', )

    def test_bench94_decision_validation(self) -> None:
        def option(i: int):
            return {'id':f'o{i}','label':f'Option {i}'}
        def question(**kw):
            return {'id':'q','prompt':'Which?','options':[option(1),option(2)],**kw}
        invalid = {'not an object': ['approve'], 'unknown key': {'buttons': ['approve']},
            'unknown action': {'actions': ['deny']}, 'repeated action': {'actions': ['approve', 'approve']},
            'no way to answer': {'actions': []},
            'too many questions': {'questions': [question(id=f'q{i}') for i in range(11)]},
            'duplicate question ids': {'questions': [question(), question()]},
            'one option': {'questions': [question(options=[option(1)])]},
            'too many options': {'questions': [question(options=[option(i) for i in range(13)])]},
            'duplicate option ids': {'questions': [question(options=[option(1), option(1)])]},
            'bad id': {'questions': [question(id='Has Space')]}, 'bad type': {'questions': [question(type='ranked')]},
            'long label': {'questions': [question(options=[option(1), {'id': 'o2', 'label': 'x' * 81}])]},
            'multi-line description': {
                'questions': [question(options=[option(1), {'id': 'o2', 'label': 'Two', 'description': 'a\nb'}])]
            }, 'missing prompt': {'questions': [question(prompt=' ')]},
            'unknown recommended': {'questions': [question(recommended='o9')]}, }
        for name,decision in invalid.items():
            with self.subTest(name), self.assertRaises(Problem):
                self.ask(decision)
        doc=self.create(title='Plain')
        with self.assertRaises(Problem):
            self.decision(doc, 'publish', decision={'actions': ['approve']})
        with self.assertRaises(Problem):
            self.decision(doc, 'submit', answers=[])
        asked=self.ask({'actions':['approve'],'questions':[question(recommended='o2')]},doc)
        self.assertEqual(asked['review_request']['actions'], ['approve', 'request_changes'],
            'request changes is always offered with questions', )
        self.assertEqual(asked['review_request']['questions'][0]['recommended'],'o2')

    def test_bench94_answers_are_human_only_complete_and_bound_to_the_revision(self) -> None:
        claim=self.store.claim({'project_id':'app'},'writer')
        doc = self.store.save_document({'task_id': self.task['id'], 'title': 'Bot proposal', 'content': 'Questions'},
            'writer', token=claim['claim_token'], )
        decision = {'actions': ['approve'], 'questions': [{'id': 'transport', 'prompt': 'Transport?', 'options': [
                    {'id': 'poll', 'label': 'Long polling'},
                    {'id': 'hook', 'label': 'Webhook', 'description': 'Needs a public URL'}, ], 'recommended': 'poll'},
                {'id': 'alerts', 'prompt': 'Alerts?', 'type': 'multiple', 'options': [
                    {'id': 'review', 'label': 'Reviews'}, {'id': 'blocked', 'label': 'Blocked'},
                    {'id': 'done', 'label': 'Done'}, ]}, ], }
        submitted=self.store.review_document(doc['id'],{'version':doc['version'],'revision':1,'action':'submit','decision':decision},'writer',claim['claim_token'])
        complete = [{'question_id': 'transport', 'option_ids': ['poll']},
            {'question_id': 'alerts', 'option_ids': ['done', 'review'], 'note': ' Not blocked '}, ]
        with self.assertRaises(Problem) as denied:
            self.store.review_document(doc['id'],{'version':submitted['version'],'revision':1,'action':'approve','answers':complete},'writer')
        self.assertEqual(denied.exception.status,403)
        wrong={'incomplete':[complete[0]],'unknown question':[*complete,{'question_id':'other','option_ids':['x']}],
               'unknown option':[complete[0],{'question_id':'alerts','option_ids':['never']}],
               'two single choices':[{'question_id':'transport','option_ids':['poll','hook']},complete[1]],
               'answered twice':[*complete,complete[0]]}
        for name,answers in wrong.items():
            with self.subTest(name), self.assertRaises(Problem):
                self.decision(submitted, 'approve', answers=answers)
        for action in ('reject','answer'):
            with self.subTest(action), self.assertRaises(Problem) as offered:
                self.decision(submitted, action, feedback='No', answers=complete)
            self.assertEqual(offered.exception.status,409)
        approved=self.decision(submitted,'approve',answers=complete)
        stored = [{'question_id': 'transport', 'option_ids': ['poll']},
            {'question_id': 'alerts', 'option_ids': ['review', 'done'], 'note': 'Not blocked'}, ]
        self.assertEqual((approved['status'],approved['answers'],approved['reviews'][-1]['answers']),('approved',stored,stored))
        self.assertEqual(self.store.detail(self.task['id'])['documents'][0]['answers'],stored)
        revised = self.store.save_document(
            {'version': approved['version'], 'title': 'Bot proposal', 'content': 'Revised'}, 'human', doc['id']
        )
        self.assertEqual((revised['review_request'],revised['answers']),(None,None),'a new revision needs a new answer')
        plain=self.decision(revised,'submit')
        self.assertIsNone(plain['review_request'])
        with self.assertRaises(Problem):
            self.decision(plain, 'approve', answers=complete)
        self.assertEqual(self.decision(plain,'reject',feedback='No')['status'],'rejected')
        self.assertEqual(
            plain['reviews'][0]['request']['questions'][0]['id'], 'transport', 'revision 1 keeps its decision'
        )

    def test_bench94_questions_only_are_answered_or_sent_back(self) -> None:
        decision={'questions':[{'id':'q','prompt':'Which?','options':[{'id':'a','label':'A'},{'id':'b','label':'B'}]}]}
        asked=self.ask(decision)
        for action in ('approve','reject'):
            with self.subTest(action), self.assertRaises(Problem):
                self.decision(asked, action, feedback='x', answers=[{'question_id': 'q', 'option_ids': ['a']}])
        changes = self.decision(
            asked, 'request_changes', feedback='Neither',
            answers=[{'question_id': 'q', 'option_ids': [], 'note': 'Want C'}]
        )
        self.assertEqual(changes['answers'],[{'question_id':'q','option_ids':[],'note':'Want C'}])
        again=self.ask(decision,changes)
        self.assertIsNone(again['answers'],'answers belong to the submission they replied to')
        answered=self.decision(again,'answer',answers=[{'question_id':'q','option_ids':['b']}])
        self.assertEqual(answered['status'],'answered')
        task=self.store.detail(self.task['id'])
        self.assertEqual(self.store.review_task(task['id'],{'version':task['version'],'action':'approve'},'human',True)['status'],'done')

    def test_bench94_documents_in_review_before_migration_keep_default_decisions(self) -> None:
        submitted=self.decision(self.create(),'submit')
        with sqlite3.connect(self.path) as db:
            db.executescript(
                'ALTER TABLE document_reviews DROP COLUMN request; ALTER TABLE document_reviews DROP COLUMN answers;'
            )
        self.store=Store(self.path)
        self.assertIsNone(self.store.document_detail(submitted['id'])['review_request'])
        self.assertEqual(self.decision(submitted,'approve')['status'],'approved')

    def test_v1_database_migration_preserves_tasks_and_is_repeatable(self) -> None:
        with sqlite3.connect(self.path) as db:
            db.executescript(
                'DROP TABLE document_reviews; DROP TABLE document_revisions; DROP TABLE documents; ALTER TABLE tasks '
                'DROP COLUMN work_type; PRAGMA user_version=1;'
            )
        migrated=Store(self.path)
        self.assertEqual(migrated.detail(self.task['id'])['work_type'],'planned')
        self.assertEqual(migrated.detail(self.task['id'])['title'],self.task['title'])
        reopened=Store(self.path)
        self.assertEqual(reopened.detail(self.task['id'])['documents'],[])
        with reopened.connect() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 13)

    def closed_task_with_document_in_review(self, status: str, fresh: bool = True) -> dict:
        if fresh:
            self.task=self.store.create_task(
                {'project_id': 'app', 'title': 'Research ' + status, 'status': 'ready', 'work_type': 'research'},
                'human')
        claim=self.store.claim({},'writer',self.task['id'])
        doc=self.store.save_document({'task_id': self.task['id'], 'title': 'Findings', 'content': 'Notes',
                                      'kind': 'research'}, 'writer', token=claim['claim_token'])
        submitted=self.store.review_document(doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'submit'},
                                             'writer', claim['claim_token'])
        task=self.store.detail(self.task['id'])
        if status=='cancelled':
            task=self.store.update_task(task['id'], {'version': task['version'], 'status': 'cancelled'}, 'human', '',
                                        True)
        self.assertEqual(task['status'], status)
        return submitted

    def test_bench_184_bench184_review_decisions_ignore_task_status_and_claim(self) -> None:
        decided_as={'approve': 'approved', 'reject': 'rejected', 'request_changes': 'changes_requested'}
        for status, action in itertools.product(('cancelled', 'done'), decided_as):
            with self.subTest(status=status, action=action):
                submitted=self.closed_task_with_document_in_review(status)
                decided=self.decision(submitted, action, feedback='Not needed')
                self.assertEqual(decided['status'], decided_as[action])
                self.assertEqual(self.store.detail(self.task['id'])['status'],
                                 'ready' if (status, action) == ('done', 'request_changes') else status)
                revised=self.store.save_document(
                    {'version': decided['version'], 'title': 'Late note', 'content': 'Still useful'},
                    'writer', decided['id'])
                self.assertEqual(revised['revision'], 2)
        self.task=self.store.create_task({'project_id': 'app', 'title': 'Claimed'}, 'human')
        submitted=self.decision(self.create(),'submit')
        task=self.store.detail(self.task['id'])
        self.store.update_task(task['id'], {'version': task['version'], 'status': 'ready', 'reason': 'Rework'}, 'human',
                               '', True)
        claim=self.store.claim({},'writer',task['id'])
        rejected=self.decision(submitted, 'reject', feedback='Not needed')
        self.assertEqual(rejected['status'], 'rejected')
        task=self.store.detail(self.task['id'])
        self.assertEqual((task['status'], task['claim_owner'], task['claim_active']), ('in_progress', 'writer', True))
        revised=self.store.save_document({'version': rejected['version'], 'title': 'Revised', 'content': 'Better'},
                                         'writer', rejected['id'], claim['claim_token'])
        self.assertEqual(revised['revision'], 2)

    def test_bench_suspect_request_changes_keeps_work_under_a_closed_parent_or_milestone_closed(self) -> None:
        for scope in ('parent', 'milestone'):
            with self.subTest(scope=scope):
                container=self.closed_container(scope)
                link={'parent_id': container['id']} if scope=='parent' else {'milestone_id': container['id']}
                self.task=self.store.create_task(
                    {'project_id': 'app', 'title': 'Research ' + scope, 'status': 'ready', 'work_type': 'research',
                     **link}, 'human')
                submitted=self.closed_task_with_document_in_review('done', fresh=False)
                self.close(scope, container)
                with self.assertRaises(Problem) as raised:
                    self.decision(submitted, 'request_changes', feedback='More evidence')
                self.assertEqual(raised.exception.status, 409)
                self.assertEqual(self.store.detail(self.task['id'])['status'], 'done')
                self.assertEqual(self.store.document_detail(submitted['id'])['status'], 'in_review')
                comments=[event['body'] for event in self.store.detail(self.task['id'])['events']
                          if event['kind']=='comment']
                self.assertEqual(len(comments), 1)
                self.assertIn('More evidence', comments[0])
                self.assertIn(submitted['id'], comments[0])

    def closed_container(self, scope: str) -> dict:
        if scope=='parent':
            return self.store.create_task({'project_id': 'app', 'title': 'Parent', 'status': 'ready'}, 'human')
        return self.store.save_milestone({'title': 'Initiative'}, 'human')

    def close(self, scope: str, container: dict) -> None:
        if scope=='parent':
            current=self.store.detail(container['id'])
            self.store.update_task(container['id'], {'version': current['version'], 'status': 'done',
                                                     'result': 'Closed'}, 'human', '', True)
            return
        current=self.store.milestone_detail(container['id'])
        self.store.save_milestone({'version': current['version'], 'status': 'done'}, 'human', container['id'], True)
