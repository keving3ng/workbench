import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import server


class StaticDigestTests(unittest.TestCase):
    def test_a_file_is_read_again_only_after_it_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.js').write_bytes(b'console.log(1);')
            with patch.object(server, 'STATIC', root), patch.dict(server._STATIC_DIGESTS, {}, clear=True):
                first = server.static_digest('app.js')
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('read again')):
                    self.assertEqual(server.static_digest('app.js'), first)
                (root / 'app.js').write_bytes(b'console.log(2222);')
                etag, body = server.static_digest('app.js')
                self.assertNotEqual(first[0], etag)
                self.assertEqual(body, b'console.log(2222);')


if __name__ == '__main__':
    unittest.main()
