import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import initiative_slots
from workbench.store import Problem, Store

CONFLICT = 409
FACTORY = {'major_initiative': True, 'work_category': 'factory'}


class MajorInitiativeSlotsBench235(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'slots.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'jem', 'name': 'Jem'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def save(self, key: str | None, data: dict, actor: str = 'human', human: bool = True) -> dict:
        version = {'version': self.store.milestone_detail(key)['version']} if key else {}
        return self.store.save_milestone({**version, **data}, actor, key, human)

    def refused(self, *args: object, **kwargs: object) -> Problem:
        with self.assertRaises(Problem) as raised:
            self.save(*args, **kwargs)
        return raised.exception

    def active_majors(self) -> list[str]:
        return sorted(m['id'] for m in self.store.milestones({}) if m['major_initiative'] and m['status'] == 'active')

    def test_bench_235_every_write_path_keeps_two_slots_and_ordinary_work_takes_none(self) -> None:
        first = self.save(None, {'title': 'Factory one', 'status': 'active', **FACTORY})
        second = self.save(None, {'title': 'Factory two', 'status': 'active', **FACTORY})
        product = self.save(None, {'title': 'Product launch', 'status': 'active', 'work_category': 'product'})
        fix = self.save(None, {'title': 'Small factory fix', 'status': 'active', 'work_category': 'factory'})
        planned = self.save(None, {'title': 'Factory three', **FACTORY})
        self.store.create_task({'project_id': 'jem', 'title': 'Fix', 'work_category': 'factory',
                                'milestone_id': fix['id']}, 'human')
        self.assertEqual(second['initiative_slots'], {'limit': 2, 'active': self.active_majors(), 'free': 0})
        for label, key, data, status in (
            ('create', None, {'title': 'Factory four', 'status': 'active', **FACTORY}, CONFLICT),
            ('activate', planned['id'], {'status': 'active'}, CONFLICT),
            ('designate active', fix['id'], {'major_initiative': True}, CONFLICT),
            ('product designation', product['id'], {'major_initiative': True}, 400),
        ):
            with self.subTest(label):
                problem = self.refused(key, data)
                self.assertEqual(problem.status, status)
                if status == CONFLICT:
                    self.assertEqual(problem.code, 'initiative_limit')
                    self.assertEqual([r['id'] for r in problem.details['active']], self.active_majors())
                    self.assertIn('swap_with', problem.message)
        for label, key, data in (
            ('agent designates', product['id'], {'major_initiative': True, 'work_category': 'factory'}),
            ('agent activates', planned['id'], {'status': 'active'}),
        ):
            with self.subTest(label):
                self.assertEqual(self.refused(key, data, 'agent', False).status, 403)
        self.save(first['id'], {'status': 'planned', 'dispatch_hold': True}, 'agent', False)
        db = sqlite3.connect(self.path)
        db.execute("UPDATE milestones SET status='active' WHERE id=?", (first['id'],))
        db.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'initiative_limit'):
            db.execute("UPDATE milestones SET status='active' WHERE id=?", (planned['id'],))
        db.close()
        self.assertEqual(len(self.active_majors()), 2)

    def test_bench_235_concurrent_activations_fill_only_the_free_slot(self) -> None:
        self.save(None, {'title': 'Running', 'status': 'active', **FACTORY})
        waiting = [self.save(None, {'title': f'Waiting {n}', **FACTORY})['id'] for n in range(3)]
        barrier = threading.Barrier(len(waiting))
        outcomes = []

        def activate(key: str) -> None:
            barrier.wait()
            try:
                self.store.save_milestone({'version': 1, 'status': 'active'}, 'human', key, True)
                outcomes.append('active')
            except Problem as problem:
                outcomes.append(problem.code)

        workers = [threading.Thread(target=activate, args=(key,)) for key in waiting]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(sorted(outcomes), ['active', 'initiative_limit', 'initiative_limit'])
        self.assertEqual(len(self.active_majors()), 2)

    def seed_decided_state(self) -> dict:
        for project in ('bullpen', 'infra'):
            self.store.save_project({'id': project, 'name': project.title()}, 'human')
        for n, s in ((1, 'planned'), (2, 'planned'), (3, 'active'), (4, 'planned')):
            self.save(None, {'title': f'Initiative {n}', 'status': s, 'work_category': 'factory'})
        tickets = {
            name: self.store.create_task({'project_id': project, 'title': name, 'priority': 2 + (name != 'second'),
                                          'milestone_id': milestone}, 'human')['id']
            for name, project, milestone in (('first', 'jem', 'I-M1'), ('second', 'jem', 'I-M4'),
                                             ('third', 'bullpen', 'I-M1'), ('fourth', 'infra', 'I-M1'),
                                             ('finished', 'jem', 'I-M1'))
        }
        doc = self.store.save_document({'project_id': 'jem', 'title': 'Rotation', 'content': 'Two slots',
                                        'kind': 'decision'}, 'human')
        self.store.update_task(tickets['finished'], {'version': 1, 'status': 'done', 'result': 'Shipped'}, 'human', '')
        self.save('I-M4', {'title': 'Initiative 4, kept by Kevin after the decision'})
        self.store.update_task(tickets['second'], {'version': 1, 'priority': 3}, 'human', '')
        self.store.save_document({'version': doc['version'], 'content': 'Later'}, 'agent', doc['id'])
        return {'doc': doc['id'], **tickets}

    def test_bench_235_migration_wires_decisions_and_swap_restores_only_unchanged_priorities(self) -> None:
        seeded = self.seed_decided_state()
        deferred = {seeded['first']: 1, seeded['second']: 2, seeded['third']: 2, seeded['finished']: 2}
        for pins in ({seeded['doc']: 3}, {seeded['doc']: 1, 'DOC-ABSENT': 1}):
            with patch.object(initiative_slots, 'DECISION_DOCUMENTS', pins):
                self.assertFalse(any(m['major_initiative'] for m in Store(self.path).milestones({})))
        with patch.multiple(initiative_slots, DECISION_DOCUMENTS={seeded['doc']: 1}, DEFERRED_PRIORITIES=deferred):
            self.store = store = Store(self.path)
            Store(self.path)
        shown = {m['id']: (m['status'], m['dispatch_hold'], m['major_initiative']) for m in store.milestones({})}
        self.assertEqual(shown, {'I-M1': ('planned', True, True), 'I-M2': ('active', False, True),
                                 'I-M3': ('active', False, True), 'I-M4': ('planned', False, False)})
        db = sqlite3.connect(self.path)
        detail = json.loads(db.execute('SELECT detail FROM one_off_migrations WHERE name=?',
                                       (initiative_slots.MIGRATION,)).fetchone()[0])
        closed = db.execute('SELECT task_id,prior_priority FROM initiative_deferrals WHERE outcome="closed"').fetchall()
        db.close()
        self.assertEqual(closed, [(seeded['finished'], 2)])
        self.assertEqual(detail['milestones']['I-M4'], 'newer_decision')
        self.assertEqual(detail['deferrals'], {seeded['first']: 'recorded', seeded['second']: 'newer_decision',
                                               seeded['third']: 'recorded', seeded['finished']: 'recorded_closed'})
        third = store.detail(seeded['third'])
        store.update_task(seeded['third'], {'version': third['version'], 'priority': 2}, 'agent', '')
        store.update_task(seeded['third'], {'version': third['version'] + 1, 'priority': 3}, 'agent', '')
        self.assertEqual(self.refused('I-M1', {'status': 'active'}).code, 'initiative_limit')
        self.assertEqual(self.refused('I-M1', {'status': 'active', 'swap_with': 'I-M3'}, 'agent', False).status, 403)
        swapped = self.save('I-M1', {'status': 'active', 'swap_with': 'I-M3'})
        self.assertEqual(swapped['initiative_slots']['active'], ['I-M1', 'I-M2'])
        self.assertEqual([r['task_id'] for r in swapped['priorities']['restored']], [seeded['first']])
        self.assertEqual([r['task_id'] for r in swapped['priorities']['kept']], [seeded['third']])
        priorities = [store.detail(seeded[name])['priority'] for name in ('first', 'third', 'fourth')]
        self.assertEqual(priorities, [1, 3, 3])
        paused = store.milestone_detail('I-M3')
        self.assertEqual((paused['status'], paused['dispatch_hold_active']), ('planned', True))
        kinds = [(e['kind'], json.loads(e['body']).get('paused_for') or json.loads(e['body']).get('swapped_out'))
                 for e in store.events(0)[-4:]]
        self.assertLessEqual({('milestone_updated', 'I-M1'), ('milestone_updated', 'I-M3')}, set(kinds))
