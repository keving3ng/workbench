import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from workbench import ticket_brief
from workbench.documents import without_revision_text
from workbench.errors import Problem
from workbench.intake import _reuse_duplicate
from workbench.mcp_tools import TOOLS
from workbench.store import Store
from workbench.ticket_brief import BUDGET_CHARS, ReadOptions
from workbench.ticket_format import STRICT_ENV, rule_triggers
from workbench.ticket_schema import WRITE_KEYS

LINK = {'target': 'https://example.com/a', 'when': 'you deploy', 'summary': 'Runbook'}
MISUSE = (
    ('comment', {'body': 'free text'}, 'type'), ('comment', {'type': 'other', 'body': 'x'}, 'type'),
    ('comment', {'type': 'note', 'to': 'codex', 'do': 'x' * 601}, 'do'),
    ('comment', {'type': 'finding', 'learned': 'a', 'evidence': 'b'}, 'changes'), ('update', {'mood': 'great'}, 'mood'),
    ('comment', {'type': 'finding', 'learned': 'a', 'evidence': 'b', 'changes': 'c', 'replaces': 999}, 'replaces'),
    ('comment', {'type': 'decision', 'what': 'a', 'by': 'kevin', 'proof': 'trust me'}, 'proof'),
    ('comment', {'type': 'handoff', 'done': 'a', 'left': 'b', 'saved_at': 'DOC-DEADBEEF'}, 'saved_at'),
    ('comment', {'type': 'note', 'to': 'a', 'do': 'b', 'links': [{**LINK, 'target': 'APP-99'}]}, 'links[0].target'),
    ('comment', {'type': 'note', 'to': 'a', 'do': 'b', 'links': [{**LINK, 'note': 'x'}]}, 'links[0].note'),
    ('comment', {'type': 'activity', 'kind': 'rejected_write', 'text': 'forged'}, 'kind'),
    ('update', {'status': 'blocked'}, 'blocker'), ('update', {'status': 'review'}, 'status'),
    ('update', {'status': 'done', 'result': 'trust me'}, 'result'), ('update', {'next': 'x' * 301}, 'next'),
    ('batch', {'tasks': [{'title': 'x', 'project_id': 'app', 'mood': 'y'}]}, 'tasks[0].mood'),
)
RAW_INSERTS = (
    "INSERT INTO comment_details VALUES({id},'APP-1','other','{{}}','[]',2,1)",
    "INSERT INTO comment_details VALUES({id},'APP-1','note','{{\"to\":\"a\"}}','[]',2,1)",
    "INSERT INTO comment_details VALUES({id},'APP-1','note','{{\"to\":\"a\",\"do\":\"b\",\"x\":1}}','[]',2,1)",
    "INSERT INTO comment_details VALUES(9999,'APP-1',NULL,'{{}}','[]',2,0)",
    "UPDATE comment_details SET conforms=1", "DELETE FROM comment_details", "UPDATE tasks SET links='{{}}'",
    "INSERT INTO inferred_dependencies VALUES('APP-1','APP-9','x','a',0)",
    "INSERT INTO ticket_now VALUES(NULL,'APP-9','a','','a',0,0,1)",
)
TOOL_WRITES = dict.fromkeys(('update_task', 'submit_for_review', 'complete'), 'update_task') | {
    name: name for name in ('create_task', 'release', 'checkpoint', 'batch_create_tasks')}


class TicketSchema(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'workbench.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.store.create_task({'project_id': 'app', 'title': 'Parser', 'status': 'ready'}, 'agent')

    def write(self, operation: str, data: dict, key: str = 'APP-1', token: str = '') -> dict:
        if operation == 'comment':
            return self.store.comment(key, data, 'agent')
        if operation == 'batch':
            return self.store.batch_create_tasks(data, 'agent')
        return self.store.update_task(key, {**data, 'version': self.store.detail(key)['version']}, 'agent', token)

    def test_bench_344_bench_372_strict_mode_refuses_misuse_and_warned_writes_are_counted(self) -> None:
        for operation, data, field in MISUSE:
            with self.subTest(field=field, data=data), patch.dict(os.environ, {STRICT_ENV: '1'}):
                with self.assertRaises(Problem) as refused:
                    self.write(operation, data)
                self.assertIn(field, [item['field'] for item in refused.exception.details['errors']])
                self.assertIn('schema-change', str(refused.exception))
                kinds = {event['id']: event['kind'] for event in self.store.events(0)}
                self.assertEqual(kinds[refused.exception.details['saved_activity_id']], 'activity')
        self.assertEqual(self.store.detail('APP-1')['status'], 'ready')
        def request(method: str, _path: str, data: dict | None = None) -> dict:
            return self.store.comment('APP-1', data, 'agent') if method == 'POST' else self.store.detail('APP-1')
        filing = SimpleNamespace(issue_number=4, issue_url='https://x/4', key='o/r#4', project_id='app')
        with patch.dict(os.environ, {STRICT_ENV: 'comments'}):
            self.assertRaises(Problem, self.write, 'comment', {'body': 'free text'})
            self.assertEqual(self.write('update', {'mood': 'great'})['schema_warnings'][0]['field'], 'mood')
            tasks = [_reuse_duplicate(request, {'id': 'APP-1'}, filing) for _ in range(2)]
        self.assertEqual(sum(event['kind'] == 'comment' for event in tasks[-1]['events']), 1)
        with patch.dict(os.environ, {STRICT_ENV: ''}):
            self.write('comment', {'body': 'private'})
            self.assertRaises(Problem, self.store.update_task, 'APP-1', {'mood': 'y', 'version': 99}, 'agent', '')
            self.store.create_task({'project_id': 'app', 'title': 'Lexer', 'mood': 'private'}, 'agent')
            self.write('batch', {'tasks': [{'title': 'x', 'project_id': 'app', **{f'm{n}': 'y' for n in range(30)}}]})
            token = self.store.claim({}, 'agent', 'APP-1')['claim_token']
            self.store.checkpoint('APP-1', {'next': 'x' * 301}, 'agent', token)
            self.store.claim({'private note': 'x', 'wbt_abcdefgh12345678': 'y'}, 'agent', 'APP-1', token, 'release')
        found = self.store.audit({'event_type': 'schema_warning'})['items'][::-1]
        self.assertEqual([(item['metadata']['operation'], item['task_id'], item['actor']) for item in found], [
            ('update_task', 'APP-1', 'agent'), ('comment', 'APP-1', 'agent'), ('create_task', 'APP-2', 'agent'),
            ('batch_create_tasks', None, 'agent'), ('checkpoint', 'APP-1', 'agent'), ('release', 'APP-1', 'agent')])
        self.assertEqual((len(found[3]['metadata']['warnings']), found[3]['metadata']['warning_count']), (20, 30))
        self.assertNotRegex(json.dumps(found), 'private|wbt_')
        counted = [event for event in self.store.events(0, 'app') if event['kind'] != 'schema_warning']
        self.assertEqual(self.store.dashboard()['projects'][0]['events'], len(counted))
        self.assertNotIn('schema_warning', [item['kind'] for item in self.store.audit({})['items']])
        advertised = {tool['name']: set(tool['inputSchema']['properties']) - {'id'} for tool in TOOLS}
        for name, operation in TOOL_WRITES.items():
            with self.subTest(tool=name):
                self.assertLessEqual(advertised[name], set(WRITE_KEYS[operation]))

    @patch.dict(os.environ, {STRICT_ENV: '1'})
    def test_bench_372_a_write_that_copies_the_example_of_its_refusal_is_accepted(self) -> None:
        self.store.save_project({'id': 'bench', 'name': 'Bench'}, 'human')
        self.store.batch_create_tasks({'project_id': 'bench', 'tasks': [{'title': name} for name in 'abc']}, 'agent')
        vague = {'cause': 'custom', 'reason': 'x', 'resolution': {'owner': 'agent', 'action': 'x'}}
        wait = {'status': 'waiting_for_results', 'waiting': {'check_after': 9e9, 'reason': 'x', 'metric': 'y'}}
        self.assertRaisesRegex(Problem, 'claim it first', self.write, 'update', wait, 'BENCH-2')
        token = self.store.claim({}, 'agent', 'BENCH-2')['claim_token']
        self.assertEqual(self.write('update', wait, 'BENCH-2', token)['status'], 'waiting_for_results')
        for key, sent in (('BENCH-1', {'status': 'blocked', 'blocker': vague}), ('BENCH-3', {'status': 'done'})):
            with self.subTest(sent=sent):
                write = {'version': 1, 'result': 'x', 'retroactive_reason': 'done before', **sent}
                with self.assertRaises(Problem) as refused:
                    self.store.update_task(key, write, 'agent', '')
                write.update({item['field']: item['example'] for item in refused.exception.details['errors']})
                self.assertEqual(self.store.update_task(key, write, 'agent', '')['status'], sent['status'])

    def test_bench_344_a_saved_refusal_holds_no_secret_at_any_depth(self) -> None:
        secret = 'Zq9' * 14 + 'a'
        data = {'type': 'other', 'claim_token': secret, 'meta': [{'claim_token': 'plain', 'note': f'used {secret}'}],
                'body': f'wbt_abcdefgh12345678 password: hunter2hunter2 https://u:pw@host/x commit {"a1" * 20}',
                'auth': f'Basic dXNlcjpodW50 Bearer eyJ.c/abc.def+1 AIza{"k9" * 18}', 'jwt': f'a-eyJ{"h" * 5000}.x'}
        with patch.dict(os.environ, {STRICT_ENV: '1'}), self.assertRaises(Problem) as refused:
            self.write('comment', data)
        with sqlite3.connect(self.path) as db:
            saved, stored = db.execute('SELECT e.body,d.fields FROM events e JOIN comment_details d ON d.event_id=e.id '
                                       'WHERE e.id=?', (refused.exception.details['saved_activity_id'],)).fetchone()
        for hidden in (secret, 'plain', 'wbt_', 'hunter2', 'u:pw', 'dXNl', 'abc.def', 'AIza', 'eyJ'):
            self.assertNotIn(hidden, saved + stored)
        self.assertIn('a1' * 20, saved)

    def test_bench_344_a_bystander_attaches_only_published_documents(self) -> None:
        self.store.claim({}, 'owner', 'APP-1')
        data = {'task_id': 'APP-1', 'title': 'Note', 'content': 'seen'}
        saved = self.store.save_document(data, 'bystander')
        self.assertEqual((saved['status'], without_revision_text(saved)['revision_count']), ('published', 1))
        self.assertNotIn('content', without_revision_text(saved)['revisions'][0])
        self.assertRaises(Problem, self.store.save_document, {**data, 'kind': 'proposal'}, 'bystander')

    def test_bench_344_a_bad_comment_id_is_refused_in_every_mode_and_never_breaks_a_read(self) -> None:
        finding = {'type': 'finding', 'learned': 'a', 'evidence': 'b', 'changes': 'c'}
        for actor, bad in ((a, b) for a in ('agent', 'human') for b in ({}, [], '1', True, 1.5)):
            with self.subTest(actor=actor, bad=bad), self.assertRaises(Problem):
                self.store.comment('APP-1', {**finding, 'replaces': bad}, actor)
        saved = self.write('comment', finding)
        with sqlite3.connect(self.path) as db:
            db.execute('DROP TRIGGER comment_details_fixed')
            db.execute('UPDATE comment_details SET conforms=0, fields=? WHERE event_id=?',
                       (json.dumps({**finding, 'replaces': {}}), saved['id']))
        self.assertEqual(self.store.brief('APP-1')['findings'][0]['learned'], 'a')

    def test_bench_344_a_claim_keeps_its_token_when_the_short_read_fails(self) -> None:
        with patch.object(ticket_brief, 'render', side_effect=TypeError('boom')), self.assertLogs('workbench.store'):
            claim = self.store.claim({'view': 'brief'}, 'owner', 'APP-1')
        self.assertTrue(claim['claim_token'] and claim['brief_error'])

    def test_bench_344_short_read_keeps_every_blocker_field_and_long_next_step(self) -> None:
        wait = {'kind': 'commit_live', 'project': 'app', 'commit': 'abcdef1'}
        blocker = {'cause': 'dependency', 'reason': 'waiting', 'check_after': '2027-01-05T00:00:00Z',
                   'resolution': {'owner': 'agent', 'action': 'recheck', 'condition': wait}}
        self.write('update', {'status': 'blocked', 'blocker': blocker})
        step = 'Run the migration by hand. ' * 20 + 'Never before the login is rotated.'
        self.write('comment', {'body': 'x', 'next': step, **{'type': 'note', 'to': 'a', 'do': 'b'}})
        read = self.store.brief('APP-1')
        shown = json.dumps([read['now'], read['open_question']])
        for value in ('dependency', 'waiting', '2027-01-05T00:00:00Z', 'agent', 'recheck', 'commit_live', 'abcdef1'):
            self.assertIn(value, shown)
        self.assertIn('now', [item['what'] for item in read['omitted']])
        self.assertEqual(self.store.brief('APP-1', ReadOptions(full=True))['now']['next'], step)
        self.assertTrue(ticket_brief.iso_time(1e20).startswith('9999-'))

    def test_bench_344_a_reviewed_decision_shows_what_kevin_saw_and_answered(self) -> None:
        data = {'task_id': 'APP-1', 'title': 'Pick a host', 'content': 'c', 'kind': 'proposal'}
        doc = self.store.save_document(data, 'agent')
        hosts = [{'id': 'a', 'label': 'Jonas'}, {'id': 'b', 'label': 'Cloudflare'}]
        ask = {'questions': [{'id': 'pick', 'prompt': 'Which host?', 'options': hosts}]}
        step = {'action': 'submit', 'version': doc['version'], 'revision': 1, 'decision': ask}
        doc = self.store.review_document(doc['id'], {**step, 'review_reason': 'proposal_review'}, 'agent')
        self.assertEqual(self.store.brief('APP-1')['links'][0]['status'], 'in_review')
        answer = {'action': 'answer', 'version': doc['version'], 'revision': 1,
                  'answers': [{'question_id': 'pick', 'option_ids': ['b']}]}
        doc = self.store.review_document(doc['id'], answer, 'human', '', True)
        self.store.save_document({'title': 'Delete the database', 'version': doc['version']}, 'agent', doc['id'])
        decision = self.store.brief('APP-1')['decisions'][0]
        self.assertEqual((decision['what'], decision['revision']), ('Pick a host', 1))
        self.assertEqual(decision['answers'], [{'question': 'Which host?', 'chosen': ['Cloudflare']}])

    def test_bench_344_odd_typed_comments_are_stored_as_not_conforming(self) -> None:
        note = {'type': 'note', 'to': 'codex', 'do': 'x'}
        odd = ({**note, 'do': '\0abc'}, {'type': 'note', 'to': 'x'}, {**note, 'do': 'y' * 700},
               {'type': 'activity', 'body': 'hi'}, {'type': 'finding', 'body': 'hi'})
        for actor, data in ((a, d) for a in ('agent', 'human') for d in odd):
            with self.subTest(actor=actor, data=data):
                self.assertTrue(self.store.comment('APP-1', data, actor)['id'])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT max(conforms) FROM comment_details').fetchone(), (0,))
            db.execute("INSERT INTO comment_details SELECT id,task_id,NULL,'{}','[]',3,0 FROM events "
                       "WHERE kind='comment' AND id NOT IN (SELECT event_id FROM comment_details) LIMIT 1")

    def test_bench_344_database_refuses_rows_that_skip_the_application(self) -> None:
        saved = self.write('comment', {'type': 'note', 'to': 'codex', 'do': 'Wait'})
        spare = self.write('comment', {'body': 'untyped'})
        with sqlite3.connect(self.path) as db:
            for statement in RAW_INSERTS:
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement.format(id=spare['id']))
            self.assertEqual(db.execute('SELECT event_id FROM comment_details').fetchall(), [(saved['id'],)])

    def test_bench_344_short_read_orders_typed_state_and_stays_in_budget(self) -> None:
        self.store.create_task({'project_id': 'app', 'title': 'Queue', 'status': 'ready'}, 'agent')
        self.write('update', {'description': 'goal ' * 900, 'context': 'why', 'depends_on': ['APP-2'],
                              'inferred_dependencies': [{'id': 'APP-2', 'reason': 'same file'}],
                              'links': [{'target': 'APP-2', 'when': 'you touch the queue'}]})
        first = self.write('comment', {'type': 'finding', 'learned': 'old', 'evidence': 'e', 'changes': 'c'})
        self.write('comment', {'type': 'finding', 'learned': 'new', 'evidence': 'e', 'changes': 'c',
                               'replaces': first['id']})
        self.write('comment', {'type': 'decision', 'what': 'Ship it', 'by': 'Kevin', 'proof': 'APP-2'})
        self.write('comment', {'type': 'activity', 'kind': 'progress', 'text': 'noise', 'next': 'Release'})
        for number in range(30):
            self.write('comment', {'body': f'{number} ' + 'history ' * 200})
        read = self.store.brief('APP-1')
        self.assertLessEqual(len(json.dumps(read)), BUDGET_CHARS)
        self.assertEqual(list(read)[:4], ['id', 'version', 'title', 'now'])
        self.assertEqual((read['now']['state'], read['now']['next'], read['now']['waiting_for']),
                         ('blocked', 'Release', 'APP-2'))
        self.assertEqual([item['learned'] for item in read['findings']], ['new'])
        self.assertEqual((read['links'][0]['summary'], read['depends_on'][0]['inferred']), ('Queue', 'same file'))
        self.assertNotIn('decisions', read)
        self.assertTrue({'comments', 'activity', 'events', 'goal'} <= {item['what'] for item in read['omitted']})
        self.assertGreater(len(self.store.brief('APP-1', ReadOptions(comments='all'))['comments']), 30)
        other, named = [self.store.save_document({'project_id': 'app', 'title': text, 'content': text}, 'agent')['id']
                        for text in ('APP-20 only', 'See APP-2.')]
        self.assertEqual([(row['target'], row.get('cited_for')) for row in self.store.brief('APP-2')['linked_from']],
                         [(named, None), ('APP-1', 'you touch the queue')])
        self.store.comment('APP-2', {'body': 'see', 'links': [{'target': other, 'when': 'you parse'}]}, 'agent')
        page = self.store.save_document({'project_id': 'app', 'title': 'Page', 'content': 'APP-2'}, 'agent')['id']
        self.store.save_project({'id': 'app', 'name': 'App', 'page_id': page}, 'human')
        for number in range(11):
            self.store.save_document({'project_id': 'app', 'title': f'N{number}', 'content': other}, 'agent')
        self.assertEqual(self.store.document_detail(other)['linked_from_total'], 12)
        self.assertEqual(len(self.store.brief('APP-2', ReadOptions(full=True))['linked_from']), 2)
        self.write('update', {'depends_on': []})
        self.assertEqual(self.store.detail('APP-1')['inferred_depends_on'], [])

    def test_bench_344_migration_only_adds_and_keeps_old_comments(self) -> None:
        self.write('comment', {'body': 'written before'})
        with sqlite3.connect(self.path) as db:
            for name in rule_triggers():
                db.execute(f'DROP TRIGGER {name}')
            for name in ('comment_details', 'ticket_now', 'status_marks', 'inferred_dependencies'):
                db.execute(f'DROP TABLE {name}')
            for name in ('context', 'links'):
                db.execute(f'ALTER TABLE tasks DROP COLUMN {name}')
            before = db.execute('SELECT * FROM events').fetchall()
        reopened = Store(self.path)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT * FROM events').fetchall(), before)
        self.assertEqual(reopened.brief('APP-1')['comments'][0]['text'], 'written before')
