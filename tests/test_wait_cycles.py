"""BENCH-174: cycles through blocker.resolution.task_id are refused, and stuck chains are reported.

Reproduces the 2026-12-18 loop: BULLPEN-83 depends on BULLPEN-82, BULLPEN-82 on INFRA-97, INFRA-97 on
INFRA-94/95/96, and INFRA-95/96 were blocked with resolution.task_id BULLPEN-83.
"""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store


def blocker(cause: str, task_id: str) -> dict:
    return {'cause': cause, 'reason': 'Needs the first real prototype',
            'resolution': {'owner': 'agent', 'action': 'Wait for the prototype', 'task_id': task_id}}


class WaitCycles(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'cycles.db')
        for project in ('bullpen', 'infra'):
            self.store.save_project({'id': project, 'name': project}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def make(self, project: str, title: str, **extra) -> str:
        data = {'project_id': project, 'title': title, 'status': 'ready', **extra}
        return self.store.create_task(data, 'human')['id']

    def chain(self, ninety_five: dict) -> dict:
        """INFRA-94..97 and BULLPEN-82/83 wired as in the incident, apart from the link under test."""
        ids = {n: self.make('infra', f'INFRA-{n}') for n in (94, 96)}
        ids[95] = self.make('infra', 'INFRA-95', **ninety_five)
        ids[97] = self.make('infra', 'INFRA-97')
        ids[82] = self.make('bullpen', 'BULLPEN-82', depends_on=[ids[97]])
        ids[83] = self.make('bullpen', 'BULLPEN-83', depends_on=[ids[82]])
        return ids

    def patch(self, key: str, data: dict) -> dict:
        version = self.store.detail(key)['version']
        return self.store.update_task(key, {'version': version, **data}, 'human', '')

    def assert_refused_naming_cycle(self, write: object, ids: list[str]) -> None:
        with self.assertRaises(Problem) as raised:
            write()
        problem = raised.exception
        self.assertEqual((problem.status, problem.code), (409, 'dependency_cycle'))
        cycle = problem.details['cycle']
        self.assertEqual((cycle[0], sorted(cycle[1:])), (cycle[-1], sorted(ids)))
        self.assertIn(' -> '.join(cycle), problem.message)

    def test_bench_174_loop_through_resolution_link_is_refused_with_cycle_named(self) -> None:
        def depends_on_closes_it() -> list[str]:
            ids = self.chain({'status': 'blocked', 'blocker': blocker('user_input', '')})
            self.patch(ids[95], {'blocker': blocker('external_system', ids[83])})
            loop = [ids[n] for n in (83, 82, 97, 95)]
            self.assert_refused_naming_cycle(lambda: self.patch(ids[97], {'depends_on': [ids[94], ids[95]]}), loop)
            self.assertEqual(self.store.detail(ids[97])['depends_on'], [])
            return loop

        def block_closes_it(cause: str) -> list[str]:
            ids = self.chain({})
            self.patch(ids[97], {'depends_on': [ids[94], ids[95], ids[96]]})
            loop = [ids[n] for n in (83, 82, 97, 95)]
            self.assert_refused_naming_cycle(
                lambda: self.patch(ids[95], {'status': 'blocked', 'blocker': blocker(cause, ids[83])}), loop)
            self.assertEqual(self.store.detail(ids[95])['status'], 'ready')
            return loop

        def batch_closes_it() -> list[str]:
            tasks = [{'ref_id': f'n{n}', 'project_id': 'infra', 'title': f'INFRA-{n}', 'status': 'ready'}
                     for n in (94, 96)]
            tasks += [
                {'ref_id': 'n95', 'project_id': 'infra', 'title': 'INFRA-95', 'status': 'blocked',
                 'blocker': blocker('external_system', '$n83')},
                {'ref_id': 'n97', 'project_id': 'infra', 'title': 'INFRA-97', 'depends_on': ['$n94', '$n95', '$n96']},
                {'ref_id': 'n82', 'project_id': 'bullpen', 'title': 'BULLPEN-82', 'depends_on': ['$n97']},
                {'ref_id': 'n83', 'project_id': 'bullpen', 'title': 'BULLPEN-83', 'depends_on': ['$n82']},
            ]
            with self.assertRaises(Problem) as raised:
                self.store.batch_create_tasks({'tasks': tasks}, 'human')
            self.assertEqual(len(raised.exception.details['cycle']), 5)
            with self.assertRaises(Problem):  # the whole batch was rolled back
                self.store.detail('INFRA-1')
            return []

        for name, run in (('depends_on', depends_on_closes_it),
                          ('dependency block', lambda: block_closes_it('dependency')),
                          ('other cause', lambda: block_closes_it('external_system')), ('batch', batch_closes_it)):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                run()

    def test_bench_174_stuck_chain_report_lists_circular_and_cancelled_chains(self) -> None:
        ids = self.chain({})
        self.patch(ids[97], {'depends_on': [ids[94], ids[95], ids[96]]})
        self.patch(ids[83], {'status': 'blocked', 'blocker': blocker('user_input', '')})
        self.patch(ids[96], {'status': 'blocked', 'blocker': blocker('user_input', '')})
        gone = self.make('infra', 'Abandoned')
        self.patch(gone, {'status': 'cancelled', 'cancellation': {'resolution': 'wont_do', 'reason': 'Dropped'}})
        self.patch(ids[94], {'status': 'blocked', 'blocker': blocker('external_system', gone)})
        found = {item['id']: item['reason'] for item in self.store.stuck_chains()['items']}
        self.assertEqual(found, {ids[94]: 'cancelled_resolution', ids[83]: 'cancelled_resolution'})
        # Data written before BENCH-174 (or by hand) can still hold a loop; the report must find it.
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET blocker=? WHERE id=?',
                       (f'{{"cause":"dependency","resolution":{{"task_id":"{ids[83]}"}}}}', ids[96]))
        found = {item['id']: item for item in self.store.stuck_chains()['items']}
        self.assertEqual(sorted(found), sorted([ids[83], ids[96], ids[94]]))
        self.assertEqual(found[ids[83]]['reason'], 'circular')
        self.assertEqual(sorted(found[ids[83]]['cycle'][1:]), sorted(ids[n] for n in (83, 82, 97, 96)))
        self.assertEqual((found[ids[94]]['reason'], found[ids[94]]['chain']), ('cancelled_resolution', [ids[94], gone]))
        self.assertEqual([i['id'] for i in self.store.stuck_chains({'project_id': 'bullpen'})['items']], [ids[83]])


if __name__ == '__main__':
    unittest.main()
