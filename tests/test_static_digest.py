import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import server


class StaticDigestTests(unittest.TestCase):
    def test_an_unchanged_file_is_not_read_again_and_keeps_its_etag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.js').write_bytes(b'console.log(1);')
            with patch.object(server, 'STATIC', root), patch.dict(server._STATIC_DIGESTS, {}, clear=True):
                first_etag, first_body = server.static_digest('app.js')
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('read again')):
                    second_etag, second_body = server.static_digest('app.js')
                self.assertEqual((first_etag, first_body), (second_etag, second_body))

    def test_a_changed_file_is_read_and_gets_a_new_etag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.js').write_bytes(b'console.log(1);')
            with patch.object(server, 'STATIC', root), patch.dict(server._STATIC_DIGESTS, {}, clear=True):
                first_etag, _ = server.static_digest('app.js')
                (root / 'app.js').write_bytes(b'console.log(2222);')
                second_etag, second_body = server.static_digest('app.js')
                self.assertNotEqual(first_etag, second_etag)
                self.assertEqual(second_body, b'console.log(2222);')


if __name__ == '__main__':
    unittest.main()
