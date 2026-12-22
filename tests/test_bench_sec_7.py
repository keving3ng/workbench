import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.claim_cache import ClaimCache, cache_path_for, hand_over


class OverriddenCacheHandsOverToSuccessor(unittest.TestCase):
    def test_sec_7_hand_over_reaches_successor_with_cache_override(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        override = str(Path(directory.name) / 'claims.json')
        with patch.dict(os.environ, {'WORKBENCH_CLAIM_CACHE': override}):
            alice = cache_path_for('alice')
            hand_over(alice, 'bob', 'APP-1', 'handed-token')
            self.assertEqual(ClaimCache(cache_path_for('bob')).get('APP-1'), 'handed-token')
            self.assertIsNone(ClaimCache(alice).get('APP-1'))
            self.assertNotEqual(cache_path_for('a/b'), cache_path_for('a_b'))
            self.assertEqual(cache_path_for('bob').parent, Path(directory.name))
