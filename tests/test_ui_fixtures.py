import unittest

from scripts.ui_fixtures import REGENERATE_COMMAND, stale_fixtures


class UiFixturesBench107(unittest.TestCase):
    def test_fixtures_match_the_api(self) -> None:
        stale = stale_fixtures()
        self.assertEqual(stale, [], f'Stale UI fixtures {stale}. Regenerate them with: {REGENERATE_COMMAND}')


if __name__ == '__main__':
    unittest.main()
