import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store


class RoleMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.store.save_project({'id': 'bench', 'name': 'Workbench'}, 'kevin')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_a_role_gets_a_profile_and_a_memory_document(self) -> None:
        ids = self.store.role_documents('chief-of-staff', 'kevin')
        self.assertNotEqual(ids['profile'], ids['memory'])
        titles = {row['title'] for row in self.store.list_documents({'project_id': 'bench'})}
        self.assertIn('Role profile: chief-of-staff', titles)
        self.assertIn('Role memory: chief-of-staff', titles)

    def test_ensuring_twice_reuses_the_same_documents(self) -> None:
        first = self.store.role_documents('chief-of-staff', 'kevin')
        second = self.store.role_documents('chief-of-staff', 'kevin')
        self.assertEqual(first, second)
        self.assertEqual(len(self.store.list_documents({'project_id': 'bench'})), 2)

    def test_the_role_can_write_its_own_memory(self) -> None:
        self.store.role_documents('chief-of-staff', 'kevin')
        written = self.store.write_role_memory('chief-of-staff', 'Pricing is on hold.', 'chief-of-staff')
        self.assertEqual(written['revision'], 2)

    def test_another_actor_cannot_write_a_role_memory(self) -> None:
        self.store.role_documents('chief-of-staff', 'kevin')
        with self.assertRaises(Problem) as refused:
            self.store.write_role_memory('chief-of-staff', 'Edited by Leon.', 'leon')
        self.assertEqual(refused.exception.status, 403)

    def test_kevin_cannot_write_a_role_memory_either(self) -> None:
        self.store.role_documents('chief-of-staff', 'kevin')
        with self.assertRaises(Problem) as refused:
            self.store.write_role_memory('chief-of-staff', 'Edited by hand.', 'kevin')
        self.assertEqual(refused.exception.status, 403)

    def test_the_generic_path_cannot_create_a_role_document(self) -> None:
        with self.assertRaises(Problem) as refused:
            self.store.save_document(
                {'project_id': 'bench', 'title': 'Role memory: leon', 'kind': 'memory', 'content': 'Planted.'},
                'leon',
            )
        self.assertEqual(refused.exception.status, 403)

    def test_the_generic_path_cannot_plant_a_role_title_with_different_case_or_spacing(self) -> None:
        with self.assertRaises(Problem) as refused:
            self.store.save_document(
                {'project_id': 'bench', 'title': '  role MEMORY: leon ', 'kind': 'memory', 'content': 'Planted.'},
                'leon',
            )
        self.assertEqual(refused.exception.status, 403)

    def test_the_generic_path_cannot_edit_a_role_memory(self) -> None:
        ids = self.store.role_documents('chief-of-staff', 'kevin')
        memory = self.store.document(self.store.connect(), ids['memory'])
        with self.assertRaises(Problem) as refused:
            self.store.save_document(
                {'version': memory['version'], 'title': memory['title'], 'kind': 'memory', 'content': 'Edited.'},
                'kevin', key=ids['memory'],
            )
        self.assertEqual(refused.exception.status, 403)

    def test_a_memory_cannot_be_written_before_the_role_exists(self) -> None:
        with self.assertRaises(Problem) as refused:
            self.store.write_role_memory('chief-of-staff', 'Too early.', 'chief-of-staff')
        self.assertEqual(refused.exception.status, 409)


if __name__ == '__main__':
    unittest.main()
