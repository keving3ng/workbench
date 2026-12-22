import tempfile
import unittest
from pathlib import Path

from workbench.store import Store


class ReleaseMatchesOnlyTheNamedTask(unittest.TestCase):
    def test_bench_262_finishing_a_ticket_does_not_release_a_block_that_names_a_longer_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'workbench.db')
            store.save_project({'id': 'app', 'name': 'App'}, 'human')
            finished = store.create_task({'project_id': 'app', 'title': 'Ten', 'status': 'ready'}, 'human')
            waiting = store.create_task(
                {
                    'project_id': 'app',
                    'title': 'Waiting',
                    'status': 'blocked',
                    'blocker': {
                        'cause': 'dependency',
                        'reason': f"Waiting on {finished['id']}0 schema change",
                        'resolution': {'owner': 'dependency_owner', 'action': 'Wait', 'task_id': ''},
                    },
                },
                'human',
            )
            current = store.detail(finished['id'])
            store.update_task(
                finished['id'],
                {
                    'version': current['version'],
                    'status': 'done',
                    'result': 'Finished with evidence',
                    'retroactive_reason': 'test',
                },
                'human',
                '',
            )
            self.assertEqual(store.detail(waiting['id'])['status'], 'blocked')
