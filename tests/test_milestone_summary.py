import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench import milestone_summary
from workbench.store import Store

DECIDE = {'review_reason': 'decision', 'reason': 'Ship option A or B?'}
USER_BLOCKER = {'cause': 'user_input', 'reason': 'Needs a login',
                'resolution': {'owner': 'user', 'action': 'Sign in', 'user_action': '1. Sign in'}}
AGENT_BLOCKER = {'cause': 'external_system', 'reason': 'Vendor API down',
                 'resolution': {'owner': 'external_party', 'action': 'Wait for the vendor'}}
STEPS = 20


class MilestoneSummaryBench241(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'summary.db'
        self.store = Store(self.path)
        for key in ('app', 'ops'):
            self.store.save_project({'id': key, 'name': key.title()}, 'human')
        self.initiatives = [self.store.save_milestone({'title': f'Initiative {n}'}, 'human') for n in (1, 2, 3)]

    def make(self, title: str, project: str = 'app', **extra) -> dict:
        return self.store.create_task({'project_id': project, 'title': title, 'status': 'ready', **extra}, 'human')

    def update(self, task: dict, **data) -> dict:
        current = self.store.detail(task['id'], 'summary')
        return self.store.update_task(task['id'], {'version': current['version'], **data}, 'human', '')

    def summary(self, key: str, **filters) -> dict:
        return self.store.milestone_detail(key, filters)['summary']

    def confirm(self, *tasks: dict) -> None:
        results = [{'task_id': t['id'], 'task_version': self.store.detail(t['id'], 'summary')['version'],
                    'outcome': 'executable'} for t in tasks]
        self.store.record_preflight({'results': results}, 'bullpen')

    def test_bench_241_i_m2_fixture_counts_each_member_once_in_both_views(self) -> None:
        self.assertEqual(self.initiatives[1]['id'], 'I-M2')
        parent = self.make('Parent with its own work', milestone_id='I-M2')
        tickets = [parent] + [self.make(f'Child {n}', parent_id=parent['id']) for n in range(4)]
        tickets += [self.make(f'Ticket {n}', milestone_id='I-M2') for n in range(24)]
        for ticket in tickets[4:16]:
            self.update(ticket, status='done', result='shipped')
        self.update(tickets[16], status='cancelled', cancellation={'resolution': 'wont_do', 'reason': 'Dropped'})
        detail = self.store.milestone_detail('I-M2')
        listed = next(m for m in self.store.milestones({}) if m['id'] == 'I-M2')
        summary = detail['summary']
        self.assertEqual((summary['members'], summary['done'], summary['counted'], summary['cancelled'],
                          summary['open'], summary['percent']), (29, 12, 28, 1, 16, 43))
        self.assertEqual((detail['progress']['done'], detail['progress']['total_tickets']), (12, 29))
        self.assertEqual(sum(summary['states'].values()), summary['open'])
        self.assertEqual(summary['states']['waiting_on_dependencies'], 1)
        self.assertEqual(summary['member_states'][parent['id']]['flags'], ['ready', 'dependencies'])
        for view in (detail, listed):
            self.assertEqual({k: v for k, v in view['summary'].items() if k != 'freshness'},
                             {k: v for k, v in summary.items() if k != 'freshness'})
        self.assertGreaterEqual(summary['freshness']['as_of'], summary['freshness']['latest_change_at'])
        self.assertEqual(summary['evidence']['preflight']['counts']['omitted'], summary['states']['omitted'])

    def test_bench_241_i_m3_fixture_twenty_ready_but_one_dependency_clear(self) -> None:
        chain = [self.make('Step 0', milestone_id='I-M3', priority=3)]
        for n in range(1, STEPS):
            chain.append(self.make(f'Step {n}', milestone_id='I-M3', priority=3 if n < STEPS - 1 else 0,
                                   depends_on=[chain[-1]['id']]))
        self.confirm(chain[0])
        summary = self.summary('I-M3')
        waiting = STEPS - 1
        self.assertEqual(sum(s['state'] != 'executable' for s in summary['member_states'].values()), waiting)
        self.assertEqual((summary['states']['executable'], summary['states']['waiting_on_dependencies']), (1, waiting))
        self.assertEqual((summary['flags']['ready'], summary['overlapping']), (STEPS, waiting))
        step = summary['next_action']
        self.assertEqual((step['id'], step['action'], step['impact'], step['urgency']),
                         (chain[0]['id'], 'start', waiting, 0))

    def test_bench_241_states_separate_running_human_decisions_holds_and_unknown(self) -> None:
        held = self.store.save_milestone({'title': 'Held', 'dispatch_hold': True}, 'human')
        running = self.make('Running', milestone_id='I-M1')
        decision = self.make('Decision', milestone_id='I-M1')
        user = self.make('User action', milestone_id='I-M1')
        external = self.make('Vendor blocked', milestone_id='I-M1')
        stale = self.make('Stale', milestone_id='I-M1')
        self.make('Not started', milestone_id='I-M1')
        self.make('Needs spec', milestone_id='I-M1', status='needs_spec')
        self.store.claim({}, 'worker', running['id'])
        claim = self.store.claim({}, 'worker', decision['id'])
        self.store.update_task(decision['id'], {'version': claim['version'], 'status': 'review', **DECIDE,
                                                'result': 'Two options'}, 'worker', claim['claim_token'])
        self.update(user, status='blocked', blocker=USER_BLOCKER)
        self.update(external, status='blocked', blocker=AGENT_BLOCKER)
        self.store.claim({}, 'worker', stale['id'])
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE tasks SET claim_until=1 WHERE id=?', (stale['id'],))
        expected = {stale['id']: 'unknown', running['id']: 'running', decision['id']: 'awaiting_human',
                    user['id']: 'awaiting_human', external['id']: 'blocked'}
        summary = self.summary('I-M1')
        for key, state in expected.items():
            with self.subTest(key=key):
                self.assertEqual(summary['member_states'][key]['state'], state)
        self.assertEqual(summary['states'], {'running': 1, 'executable': 0, 'stale_evidence': 0, 'omitted': 1,
                                             'unsupported': 0, 'waiting_on_dependencies': 0, 'blocked': 2,
                                             'awaiting_release': 0, 'awaiting_human': 2, 'unknown': 1})
        self.assertEqual((summary['decisions_for_kevin'], summary['actions_for_kevin']), (1, 1))
        self.assertEqual(summary['next_action']['action'], 'decide')
        self.make('Held start', milestone_id=held['id'])
        held_summary = self.summary(held['id'])
        self.assertEqual((held_summary['states']['blocked'], held_summary['decisions_for_kevin']), (1, 0))
        self.assertEqual(held_summary['next_action']['action'], 'lift_hold')
        self.make('Merged', milestone_id='I-M2', status='blocked', blocker={**AGENT_BLOCKER, 'cause': 'release'})
        merged = self.summary('I-M2')
        late = self.make('Early', milestone_id='I-M3', status='blocked', depends_on=[stale['id']],
                         blocker={**AGENT_BLOCKER, 'cause': 'release'})
        self.assertEqual(self.summary('I-M3')['member_states'][late['id']]['state'], 'waiting_on_dependencies')
        self.assertEqual((merged['states']['awaiting_release'], merged['states']['blocked'], merged['next_action']),
                         (1, 0, None), 'BENCH-441: finished work waiting for a release is not stuck')

    def test_bench_241_next_action_ranks_impact_visibility_external_blockers_and_cycles(self) -> None:
        outside = self.make('Outside blocker', project='ops', priority=3)
        gated = [self.make(f'Gated {n}', milestone_id='I-M1', depends_on=[outside['id']]) for n in range(3)]
        lone = self.make('Lone urgent-ish', milestone_id='I-M1', priority=1)
        self.confirm(lone)
        summary = self.summary('I-M1')
        self.assertEqual(summary['members'], 4)
        self.assertEqual([b['id'] for b in summary['external_blockers']], [outside['id']])
        self.assertEqual(summary['states']['waiting_on_dependencies'], 3)
        step = summary['next_action']
        self.assertEqual((step['id'], step['action'], step['member'], step['impact']), (lone['id'], 'start', True, 0))
        self.assertEqual(summary['next_actions'][1]['id'], outside['id'])
        self.assertEqual(summary['next_actions'][1]['unlocks'], sorted(t['id'] for t in gated))
        self.update(lone, priority=2)
        self.assertEqual(self.summary('I-M1')['next_action']['id'], outside['id'])
        self.store.save_project({'id': 'ops', 'name': 'Ops', 'status': 'paused', 'status_reason': 'Quiet'}, 'human')
        hidden = self.summary('I-M1')
        self.assertEqual((hidden['next_action']['id'], hidden['hidden_actions'], hidden['external_blockers']),
                         (lone['id'], 1, []))
        self.assertEqual(self.summary('I-M1', include_paused='true')['next_action']['id'], outside['id'])
        with sqlite3.connect(self.path) as db:
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('INSERT INTO dependencies(task_id,depends_on) VALUES(?,?)', (gated[0]['id'], gated[1]['id']))
            db.execute('INSERT INTO dependencies(task_id,depends_on) VALUES(?,?)', (gated[1]['id'], gated[0]['id']))
            db.execute('INSERT INTO dependencies(task_id,depends_on) VALUES(?,?)', (lone['id'], 'GONE-1'))
        looped = self.summary('I-M1', include_paused='true')
        self.assertEqual(looped['cycles'], sorted([gated[0]['id'], gated[1]['id']]))
        self.assertEqual((looped['partial'], looped['missing']), (True, ['GONE-1']))
        self.assertEqual(looped['member_states'][lone['id']]['state'], 'unknown')
        self.assertEqual(sum(looped['states'].values()), looped['open'])
        self.assertIn('break_cycle', {a['action'] for a in looped['next_actions']})

    def test_bench_246_successors_in_other_milestones_are_listed_once_without_titles_or_progress(self) -> None:
        outside = self.make('Outside blocker', project='ops')
        member = self.make('Member', milestone_id='I-M1', depends_on=[outside['id']])
        first = self.make('Elsewhere first', milestone_id='I-M2', depends_on=[member['id']])
        shared = self.make('Elsewhere shared', milestone_id='I-M2', depends_on=[member['id'], first['id']])
        looped = self.make('Elsewhere looped', milestone_id='I-M2', depends_on=[shared['id']])
        partner = self.make('Elsewhere partner', milestone_id='I-M2', depends_on=[looped['id']])
        sibling = self.make('Held only by the outside blocker', milestone_id='I-M3', depends_on=[outside['id']])
        finished = self.make('Finished elsewhere', milestone_id='I-M2', status='done', result='shipped')
        with sqlite3.connect(self.path) as db:
            db.execute('PRAGMA foreign_keys=OFF')
            db.executemany('INSERT INTO dependencies(task_id,depends_on) VALUES(?,?)',
                           [(looped['id'], partner['id']), (finished['id'], member['id'])])
        summary = self.summary('I-M1')
        self.assertEqual(summary['successors'], {outside['id']: sorted([member['id'], sibling['id']]),
            member['id']: sorted([first['id'], shared['id']]), first['id']: [shared['id']],
            shared['id']: [looped['id']], looped['id']: [partner['id']], partner['id']: [looped['id']]})
        elsewhere = summary['downstream_outside']
        self.assertEqual([item['id'] for item in elsewhere],
                         sorted([first['id'], shared['id'], looped['id'], partner['id'], sibling['id']]))
        self.assertEqual({item['id']: item['milestone_id'] for item in elsewhere}[sibling['id']], 'I-M3')
        self.assertTrue(all(set(item) == {'id', 'milestone_id', 'project_id', 'status'} for item in elsewhere))
        self.assertEqual((summary['members'], summary['counted'], summary['open'], summary['percent']), (1, 1, 1, 0))
        self.assertEqual(sum(summary['states'].values()), 1)

    def test_outside_blocker_that_follows_a_member_is_an_outside_blocker_not_elsewhere(self) -> None:
        first = self.make('Member first', milestone_id='I-M1')
        outside = self.make('Outside between', project='ops', depends_on=[first['id']])
        self.make('Member after', milestone_id='I-M1', depends_on=[outside['id']])
        summary = self.summary('I-M1')
        self.assertEqual([item['id'] for item in summary['external_blockers']], [outside['id']])
        self.assertEqual(summary['downstream_outside'], [])

    def test_bench_332_open_project_milestone_leaves_unassigned_tickets_out(self) -> None:
        milestone = self.store.save_milestone({'title': 'Project milestone', 'project_id': 'app'}, 'human')
        unassigned = self.make('Unassigned prerequisite')
        member = self.make('Member', milestone_id=milestone['id'], depends_on=[unassigned['id']])
        detail = self.store.milestone_detail(milestone['id'])
        self.assertEqual([task['id'] for task in detail['tasks']], [member['id']])
        self.assertEqual([task['id'] for task in detail['summary']['external_blockers']], [unassigned['id']])
        self.update(member, status='cancelled', cancellation={'resolution': 'wont_do', 'reason': 'Dropped'})
        version = self.store.milestone_detail(milestone['id'])['version']
        closed = self.store.save_milestone({'version': version, 'status': 'done'}, 'human', milestone['id'])
        self.assertEqual(closed['status'], 'done')

    def test_percent_regression_one_open_ticket_in_two_hundred_never_reads_as_100(self) -> None:
        total = 200
        tasks = {f'APP-{n}': dict.fromkeys(milestone_summary.TASK_COLUMNS) | {'id': f'APP-{n}', 'status': 'done'}
                 for n in range(total)}
        tasks['APP-0']['status'] = 'ready'
        snap = milestone_summary.Snapshot(tasks, {}, {}, {}, set(), 0.0, False)
        summary = milestone_summary.summarize(snap, list(tasks))
        self.assertEqual((summary['done'], summary['open'], summary['percent']), (total - 1, 1, 99))
