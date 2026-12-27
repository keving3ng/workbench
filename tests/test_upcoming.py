import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.spend import ZONE
from workbench.store import Store

AGENT = {'owner': 'agent', 'action': 'Compare the results'}
HOLD = {'kind': 'hold_cleared', 'label': 'human-step'}
WAIT = {'reason': 'Trial running', 'metric': 'cache hit rate'}


class UpcomingBench346(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'upcoming.db'
        self.store = Store(path)
        self.noon = datetime.now(ZONE).replace(hour=12, minute=0, second=0, microsecond=0)
        self.minute_ago = (datetime.now(ZONE) - timedelta(minutes=1)).timestamp()
        for key in ('app', 'idle', 'old'):
            self.store.save_project({'id': key, 'name': key.title()}, 'human')
        environment = patch.dict('os.environ', {'WORKBENCH_DB': str(path)})
        environment.start()
        self.addCleanup(environment.stop)

    def day(self, days: int) -> str:
        return (self.noon + timedelta(days=days)).date().isoformat()

    def at(self, days: int) -> float:
        return (self.noon + timedelta(days=days)).timestamp()

    def blocked(self, title: str, days: int | None, **resolution: object) -> str:
        blocker = {'cause': 'custom', 'reason': title, 'resolution': {**AGENT, **resolution}}
        blocker.update({} if days is None else {'check_after': self.at(days) if days else self.minute_ago})
        return self.store.create_task(
            {'project_id': 'app', 'title': title, 'status': 'blocked', 'blocker': blocker}, 'agent')['id']

    def milestone(self, days: int, project: str = 'app', **fields: object) -> str:
        return self.store.save_milestone({'project_id': project, 'title': f'Goal {days}',
                                          'target_date': self.day(days), **fields}, 'human', human=True)['id']

    def seed(self) -> dict[str, str]:
        waiting = [self.store.create_task({'project_id': project, 'title': 'Trial'}, 'agent')['id']
                   for project in ('app', 'idle', 'old')]
        for key in waiting:
            self.store.update_task(key, {'version': 1, 'status': 'waiting_for_results',
                                         'waiting': {**WAIT, 'check_after': self.at(4)}}, 'human', '')
        nightly = {'title': 'Nightly', 'recurrence': {'kind': 'daily', 'time': '02:00'}, 'next_run_at': self.at(3)}
        schedules = [self.store.create_schedule({'project_id': project, **nightly, **fields}, 'agent')['id']
                     for project, fields in (('app', {}), ('app', {'enabled': False}), ('idle', {}), ('old', {}))]
        ids = {'late': self.blocked('Late', 0), 'late_goal': self.milestone(-3), 'goal': self.milestone(0),
               'schedule': schedules[0], 'waiting': waiting[0], 'blocked': self.blocked('Dated', 5), 'resume': 'idle'}
        for project in ('idle', 'old'):
            self.milestone(1, project)
            self.milestone(1, '', project_ids=[project])
        self.milestone(1, status='cancelled')
        for title, days, resolution in (('Default', None, {}), ('Hold', 1, {'condition': HOLD}),
                                        ('Leon', 1, {'action': 'Leon reviews'})):
            self.blocked(title, days, **resolution)
        for project, status in (('idle', 'paused'), ('old', 'archived')):
            self.store.save_project({'status': status, 'resume_on': self.day(6)}, 'human', project)
        return ids

    def test_bench_346_one_call_lists_every_kind_overdue_first_and_only_counts_routine_check_backs(self) -> None:
        ids = self.seed()
        found = mcp.call('upcoming', {})
        order = ['late_goal', 'late', 'goal', 'schedule', 'waiting', 'blocked', 'resume']
        kinds = ['milestone', 'check_back', 'milestone', 'schedule', 'check_back', 'check_back', 'project_resume']
        self.assertEqual([(r['kind'], r['id']) for r in found['items']],
                         list(zip(kinds, [ids[name] for name in order], strict=True)))
        self.assertEqual([r['overdue'] for r in found['items']], [True] * 2 + [False] * 5)
        self.assertEqual([r['due'] for r in found['items'] if 'T' not in r['due']], [self.day(n) for n in (-3, 0, 6)])
        self.assertEqual([datetime.fromisoformat(r['due']).timestamp() for r in found['items'][3:6]],
                         [self.at(n) for n in (3, 4, 5)])
        self.assertEqual((found['routine_check_backs_hidden'], found['total'], found['next_offset']), (3, 7, None))
        self.assertEqual(found['counts'],
                         {'milestone': 2, 'check_back': 3, 'project_resume': 1, 'schedule': 1, 'follow_up': 0})
        self.assertLess(len(json.dumps(found['items'][0])), 250)

    def test_bench_346_filters_by_kind_range_and_page_and_refuses_bad_ones(self) -> None:
        ids = self.seed()
        for filters, expected, hidden in (
            ({'kind': 'milestone'}, ['late_goal', 'goal'], 0),
            ({'from': self.day(3), 'to': self.day(4)}, ['schedule', 'waiting'], 0),
            ({'to': self.day(2)}, ['late_goal', 'late', 'goal'], 3),
            ({'limit': 2, 'offset': 1}, ['late', 'goal'], 3),
        ):
            with self.subTest(filters=filters):
                found = mcp.call('upcoming', filters)
                self.assertEqual([r['id'] for r in found['items']], [ids[name] for name in expected])
                self.assertEqual(found['routine_check_backs_hidden'], hidden)
        everything = mcp.call('upcoming', {'include_routine': True})
        self.assertEqual((everything['total'], everything['routine_check_backs_hidden']), (10, 0))
        self.assertEqual({r['title'] for r in everything['items'] if r.get('routine')}, {'Default', 'Hold', 'Leon'})
        for bad in ({'kind': 'x'}, {'from': 'soon'}, {'to': '20270131'}, {'from': '2027-02-01', 'to': '2027-01-31'}):
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, 'HTTP 400'):
                mcp.call('upcoming', bad)

    def test_bench_347_a_follow_up_is_updated_by_its_key_listed_until_done_and_added_to_an_old_database(self) -> None:
        with self.store.connect() as db:
            db.execute('DROP TABLE follow_ups')
        Store(self.store.path)
        added = {'key': 'trial', 'project_id': 'app', 'title': 'Check it', 'due': self.day(7), 'source': 'BENCH-1'}
        for sent in (added, added, {'key': 'trial', 'due': self.day(2)}):
            mcp.call('save_follow_up', sent)
        rows = mcp.call('upcoming', {})['items']
        self.assertEqual([(r['kind'], r['id'], r['due'], r['source']) for r in rows],
                         [('follow_up', 'trial', self.day(2), 'BENCH-1')])
        saved = [e for e in mcp.call('events', {'project_id': 'app'})['items'] if e['kind'] == 'follow_up_saved']
        self.assertEqual(len(saved), 2)
        self.assertTrue(mcp.call('save_follow_up', {'key': 'trial', 'done': True})['done'])
        self.assertEqual(mcp.call('upcoming', {})['items'], [])
        for bad in ({'key': 'new', 'project_id': 'app'}, {'key': 'trial', 'due': 'soon'}):
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, 'HTTP 400'):
                mcp.call('save_follow_up', bad)

    def test_bench_350_an_incident_is_filed_updated_listed_and_found_through_mcp(self) -> None:
        fix = self.store.create_task({'project_id': 'app', 'title': 'Guard'}, 'agent')['id']
        filed = mcp.call('save_incident', {'project_id': 'app', 'happened_at': self.day(-1),
                                           'broke': 'Login page', 'cause': 'Expired zebracert'})
        changed = mcp.call('save_incident', {'id': filed['id'], 'version': filed['version'], 'prevention': [fix]})
        self.assertEqual(changed['status'], 'published')
        listed = mcp.call('documents', {'kind': 'incident'})['items']
        self.assertEqual([row['incident'] for row in listed], [{
            'happened_at': self.day(-1), 'broke': 'Login page', 'cause': 'Expired zebracert', 'prevention': [fix]}])
        with self.assertRaisesRegex(RuntimeError, 'reserved'):
            mcp.call('save_document', {'project_id': 'app', 'title': 'x', 'content': 'y', 'source': {'incident': 'z'}})
        old = mcp.call('save_document', {'project_id': 'app', 'title': 'Old', 'content': 'y'})
        with self.store.connect() as db:
            db.execute('UPDATE documents SET source=? WHERE id=?', ('{"incident": "z"}', old['id']))
        self.assertEqual(sum('incident' in row for row in mcp.call('documents', {})['items']), 1)
        found = mcp.call('search_content', {'q': 'zebracert'})['items']
        self.assertEqual([row['id'] for row in found], [filed['id']])
        for tool, sent, refusal in (
            ('save_incident', {'id': filed['id'], 'version': filed['version'], 'cause': 'Other'}, 'HTTP 409'),
            ('save_incident', {'id': filed['id'], 'version': changed['version'], 'prevention': ['APP-99']}, 'HTTP 404'),
            ('save_document', {'id': filed['id'], 'version': changed['version'], 'title': 'x', 'content': 'y'},
             'save_incident'),
        ):
            with self.subTest(sent=sent), self.assertRaisesRegex(RuntimeError, refusal):
                mcp.call(tool, sent)

    def test_bench_371_a_check_back_date_at_the_edge_of_the_calendar_still_lists_and_reads(self) -> None:
        for written in ('0001-01-01T00:00:00Z', '0001-01-01T00:00:00+14:00', '9999-12-31T23:59:59-12:00'):
            with self.subTest(written=written), patch.object(self, 'at', return_value=written):
                key = self.blocked(written, 1)
                due = {row['id']: row['due'] for row in mcp.call('upcoming', {})['items']}
                self.assertEqual(due[key][:4], written[:4])
                self.assertEqual(self.store.brief(key)['open_question']['check_after'][:4], written[:4])
