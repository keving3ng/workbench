"""BENCH-124: a paused project is left alone by every way an agent finds or claims work. BENCH-186: it parks its
open tickets until it resumes."""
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
        def make(project: str, status: str, depends_on: tuple = (), **resolution) -> str:
            resolution = {'owner': 'user', 'action': 'Sign in', **resolution}
            blocker = {'cause': 'user_input', 'reason': 'sign in', 'resolution': resolution}
            key = self.store.create_task({'project_id': project, 'title': status, 'status': 'blocked',
                                          'blocker': blocker, 'depends_on': list(depends_on)}, 'human')['id']
            if status == 'review':
                self.store.update_task(key, {'version': 1, 'status': 'review', 'result': 'Pick'}, 'human', '', True)
            return key

        live = [make('live', 'blocked'), make('live', 'review')]
        idle = [make('idle', 'blocked'), make('idle', 'review')]
        # Like INFRA-105 waiting on Filmdiary: through the blocker's resolution ticket or an open dependency.
        waits_on_idle = [make('live', 'blocked', task_id=idle[0]), make('live', 'blocked', depends_on=idle[:1])]

        def queues(**filters) -> dict:
            return {
                'ready': [t['id'] for t in self.store.ready_queue(filters)['items']],
                'blocked': [t['id'] for t in self.store.listing({**filters, 'status': 'blocked'})],
                'actions': [t['id'] for t in self.store.your_actions(filters)['items']],
                'review': [t['id'] for t in self.store.listing({**filters, 'status': 'review'})],
                'review_queue': [item['key'] for item in self.store.review_queue(filters)],
                'counts': [self.store.status_counts(filters).get(s) for s in ('blocked', 'review')],
            }

        def expected(ready: list, blocked: list, review: list) -> dict:
            return {'ready': ready, 'blocked': blocked, 'actions': blocked, 'review': review, 'review_queue': review,
                    'counts': [len(blocked), len(review)]}

        ready = [self.live['id'], self.idle['id']]
        everywhere = expected(ready, [live[0], idle[0], *waits_on_idle], [live[1], idle[1]])
        self.pause()
        # BENCH-186 parked idle[0]; block it again, as an agent might while the project is paused.
        blocker = {'cause': 'user_input', 'reason': 'sign in', 'resolution': {'owner': 'user', 'action': 'Sign in'}}
        self.store.update_task(idle[0], {'version': 2, 'status': 'blocked', 'blocker': blocker}, 'human', '')
        self.assertEqual(queues(), expected([self.live['id']], live[:1], live[1:]))
        self.assertEqual(self.store.review_count(), 1)
        # The re-blocked idle[0] is now the newest manual action, and BENCH-186 parked the ready IDLE-1.
        everywhere['actions'] = [live[0], *waits_on_idle, idle[0]]
        self.assertEqual(queues(include_paused='true'), {**everywhere, 'ready': [self.live['id']]})
        named = queues(project_id='idle')
        self.assertEqual([named['blocked'], named['actions'], named['review']], [idle[:1], idle[:1], idle[1:]])
        self.assertEqual([self.store.detail(key)['status'] for key in idle], ['blocked', 'review'])
        self.store.save_project({'status': 'active'}, 'human', 'idle')
        self.assertEqual(queues(), everywhere)
        self.assertEqual(self.store.review_count(), 2)

    def test_bench_186_pausing_parks_open_tickets_filing_parks_and_resuming_returns_them_to_ready(self) -> None:
        blocker = {'cause': 'user_input', 'reason': 'sign in', 'resolution': {'owner': 'user', 'action': 'Sign in'}}
        blocked = self.store.create_task({'project_id': 'idle', 'title': 'Manual', 'status': 'blocked',
                                          'blocker': blocker}, 'human')['id']
        spec = self.store.create_task({'project_id': 'idle', 'title': 'Spec', 'status': 'needs_spec'}, 'human')['id']
        claimed = self.store.create_task({'project_id': 'idle', 'title': 'Busy', 'status': 'ready'}, 'human')['id']
        self.store.claim({}, 'agent', claimed)
        self.pause()
        filed = [self.store.create_task({'project_id': 'idle', 'title': 'Late', 'status': 'blocked',
                                         'blocker': blocker}, 'human')['id'],
                 self.store.batch_create_tasks({'project_id': 'idle', 'tasks': [{'title': 'Batch'}]}, 'agent')[
                     'items'][0]['id']]
        external = self.store.create_task({'project_id': 'idle', 'title': 'Ext', 'status': 'ready',
                                           'labels': ['paused-project'], 'source': {'external': True}}, 'human')['id']
        parked = [self.idle['id'], blocked, *filed]

        def state(keys: list) -> list:
            return [(self.store.detail(k)['status'], self.store.detail(k)['labels']) for k in keys]

        self.assertEqual(state(parked), [('needs_spec', ['paused-project'])] * 4)
        self.assertEqual(self.store.detail(blocked)['blocker'], None)
        self.assertEqual(self.store.your_actions({'include_paused': 'true'})['items'], [])
        self.assertEqual(self.store.listing({'project_id': 'idle', 'status': 'blocked'}), [])
        self.assertEqual(state([spec, claimed]), [('needs_spec', []), ('in_progress', [])])
        self.store.save_project({'status': 'active'}, 'human', 'idle')
        self.assertEqual(state(parked), [('ready', [])] * 4)
        self.assertEqual(state([spec, external]), [('needs_spec', []), ('needs_spec', ['paused-project'])])

    def test_save_project_tool_accepts_the_status_fields(self) -> None:
        properties = {tool['name']: tool for tool in mcp.TOOLS}['save_project']['inputSchema']['properties']
        self.assertEqual(properties['status']['enum'], ['active', 'paused', 'archived'])
        self.assertIn('status_reason', properties)


if __name__ == '__main__':
    unittest.main()
