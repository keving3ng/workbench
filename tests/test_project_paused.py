"""BENCH-124: a paused project is left alone by every way an agent finds or claims work."""
import tempfile
import unittest
from pathlib import Path

from workbench import mcp
from workbench.store import Problem, Store

REASON = 'hiatus (Kevin, 2026-12-10)'


class ProjectPaused(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'paused.db')
        self.store.save_project({'id': 'live', 'name': 'Live'}, 'human')
        self.store.save_project({'id': 'idle', 'name': 'Idle'}, 'human')
        self.live = self.store.create_task({'project_id': 'live', 'title': 'Live work', 'status': 'ready'}, 'human')
        self.idle = self.store.create_task({'project_id': 'idle', 'title': 'Idle work', 'status': 'ready'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def pause(self, **fields) -> dict:
        return self.store.save_project({'status': 'paused', 'status_reason': REASON, **fields}, 'human', 'idle')

    def test_projects_default_to_active_and_can_be_paused_with_a_reason_and_resume_date(self) -> None:
        self.assertEqual(self.store.projects()[0]['status'], 'active')
        paused = self.pause(resume_on='2027-03-01')
        self.assertEqual(
            (paused['status'], paused['status_reason'], paused['resume_on']), ('paused', REASON, '2027-03-01')
        )
        self.assertEqual(self.store.project_context('idle', ['project'])['project']['status'], 'paused')
        with self.assertRaises(Problem):
            self.store.save_project({'status': 'sleeping'}, 'human', 'idle')
        resumed = self.store.save_project({'status': 'active'}, 'human', 'idle')
        self.assertEqual((resumed['status'], resumed['status_reason'], resumed['resume_on']), ('active', '', ''))

    def test_paused_project_tasks_are_left_out_of_ready_queue_next_task_and_claim_next(self) -> None:
        self.pause()
        self.assertEqual([t['id'] for t in self.store.ready_queue()['items']], [self.live['id']])
        self.assertEqual(self.store.ready_queue({'project_id': 'idle'})['items'], [])
        self.assertEqual(self.store.next_task({'project_id': 'idle'}, 'agent')['next_task'], None)
        self.assertEqual(self.store.next_task({}, 'agent')['next_task']['id'], self.live['id'])
        with self.assertRaises(Problem) as raised:
            self.store.claim({'project_id': 'idle'}, 'agent')
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(raised.exception.code, 'project_paused')

    def test_direct_claim_of_a_paused_ticket_is_a_409_project_paused_that_names_the_reason(self) -> None:
        self.pause()
        with self.assertRaises(Problem) as raised:
            self.store.claim({}, 'agent', self.idle['id'])
        self.assertEqual((raised.exception.status, raised.exception.code), (409, 'project_paused'))
        self.assertIn(REASON, raised.exception.message)

    def test_work_in_flight_can_still_be_released_and_resuming_makes_tickets_claimable_again(self) -> None:
        claim = self.store.claim({}, 'agent', self.idle['id'])
        self.pause()
        self.store.claim({}, 'agent', self.idle['id'], claim['claim_token'], 'release')
        self.store.save_project({'status': 'active'}, 'human', 'idle')
        self.assertEqual(self.store.claim({'project_id': 'idle'}, 'agent')['id'], self.idle['id'])

    def test_bench_185_paused_tickets_leave_the_manual_blocked_and_review_queues_until_resume(self) -> None:
        blocker = {'cause': 'user_input', 'reason': 'sign in', 'resolution': {'owner': 'user', 'action': 'Sign in'}}
        made = {}
        for project in ('live', 'idle'):
            made[project] = [
                self.store.create_task(
                    {'project_id': project, 'title': 'Wait', 'status': 'blocked', 'blocker': blocker}, 'human'
                )['id'],
                self.store.create_task({'project_id': project, 'title': 'Decide'}, 'human')['id'],
            ]
            self.store.update_task(made[project][1], {'version': 1, 'status': 'review', 'result': 'Pick one'}, 'human', '', True)
        everywhere = {'ready': [self.live['id'], self.idle['id']], 'blocked': [], 'review': []}
        for project in ('live', 'idle'):
            everywhere['blocked'].append(made[project][0])
            everywhere['review'].append(made[project][1])
        only_live = {'ready': [self.live['id']], 'blocked': [made['live'][0]], 'review': [made['live'][1]]}

        def queues(**filters) -> dict:
            return {
                'ready': [t['id'] for t in self.store.ready_queue(filters)['items']],
                'blocked': [t['id'] for t in self.store.listing({**filters, 'status': 'blocked'})],
                'review': [t['id'] for t in self.store.listing({**filters, 'status': 'review'})],
                'actions': [t['id'] for t in self.store.your_actions(filters)['items']],
                'review_queue': [item['key'] for item in self.store.review_queue(filters)],
                'counts': {k: v for k, v in self.store.status_counts(filters).items() if k != 'ready'},
            }

        def expected(ids: dict) -> dict:
            return {
                **ids,
                'actions': ids['blocked'],
                'review_queue': ids['review'],
                'counts': {'blocked': len(ids['blocked']), 'review': len(ids['review'])},
            }

        self.pause()
        self.assertEqual(queues(), expected(only_live))
        self.assertEqual(self.store.review_count(), 1)
        self.assertEqual(queues(include_paused='true'), expected(everywhere))
        named = queues(project_id='idle')
        self.assertEqual((named['blocked'], named['actions'], named['review']), (made['idle'][:1], made['idle'][:1],
                                                                                   made['idle'][1:]))
        self.assertEqual([self.store.detail(key)['status'] for key in made['idle']], ['blocked', 'review'])
        self.store.save_project({'status': 'active'}, 'human', 'idle')
        self.assertEqual(queues(), expected(everywhere))
        self.assertEqual(self.store.review_count(), 2)

    def test_save_project_tool_accepts_the_status_fields(self) -> None:
        properties = {tool['name']: tool for tool in mcp.TOOLS}['save_project']['inputSchema']['properties']
        self.assertEqual(properties['status']['enum'], ['active', 'paused', 'archived'])
        self.assertIn('status_reason', properties)


if __name__ == '__main__':
    unittest.main()
