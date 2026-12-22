import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.claim_cache import ClaimCache, cache_path_for


class SanitizedAgentNamesKeepSeparateCaches(unittest.TestCase):
    def test_sec_3_names_that_sanitize_alike_get_distinct_caches(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.dict(os.environ, {}, clear=False), \
                patch('workbench.claim_cache.DEFAULT_CACHE_DIRECTORY', Path(directory.name)):
            os.environ.pop('WORKBENCH_CLAIM_CACHE', None)
            slashed, underscored = cache_path_for('a/b'), cache_path_for('a_b')
            self.assertNotEqual(slashed, underscored)
            ClaimCache(slashed).remember('APP-1', 'slashed-token')
            self.assertIsNone(ClaimCache(underscored).get('APP-1'))
            self.assertEqual(underscored, Path(directory.name) / 'a_b.json')
