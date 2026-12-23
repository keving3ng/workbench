import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from workbench.auth import AuthStore
from workbench.store import Store

STALE_LAST_USED_AT = 0.0
MAX_READ_SECONDS = 2.0


class TokenLastUsedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'workbench.db'
        self.store = Store(self.path)
        self.auth = AuthStore(self.store)
        self.raw = self.auth.mint_token({'agent': 'leon'}, 'kevin')['token']
        self.token_id = self.auth.list_tokens()[0]['id']
        self.make_last_used_stale()

    def tearDown(self) -> None:
        self.directory.cleanup()

    def make_last_used_stale(self) -> None:
        with self.store.connect() as db:
            db.execute('UPDATE agent_tokens SET last_used_at=? WHERE id=?', (STALE_LAST_USED_AT, self.token_id))
            db.commit()

    def stored_last_used_at(self) -> float:
        with self.store.connect() as db:
            row = db.execute('SELECT last_used_at FROM agent_tokens WHERE id=?', (self.token_id,)).fetchone()
        return float(row['last_used_at'])

    def test_a_read_with_a_valid_token_answers_at_once_while_another_write_holds_the_database(self) -> None:
        locker = sqlite3.connect(self.path, isolation_level=None)
        locker.execute('BEGIN IMMEDIATE')
        try:
            started = time.monotonic()
            token = self.auth.lookup_token(self.raw)
            elapsed = time.monotonic() - started
        finally:
            locker.execute('ROLLBACK')
            locker.close()
        self.assertIsNotNone(token)
        self.assertLess(elapsed, MAX_READ_SECONDS)

    def test_a_revoked_token_is_still_refused_while_another_write_holds_the_database(self) -> None:
        self.auth.revoke_token(self.token_id, 'kevin')
        locker = sqlite3.connect(self.path, isolation_level=None)
        locker.execute('BEGIN IMMEDIATE')
        try:
            token = self.auth.lookup_token(self.raw)
        finally:
            locker.execute('ROLLBACK')
            locker.close()
        self.assertIsNone(token)

    def test_an_unknown_token_is_still_refused_while_another_write_holds_the_database(self) -> None:
        locker = sqlite3.connect(self.path, isolation_level=None)
        locker.execute('BEGIN IMMEDIATE')
        try:
            token = self.auth.lookup_token('wbt_not-a-real-token')
        finally:
            locker.execute('ROLLBACK')
            locker.close()
        self.assertIsNone(token)

    def test_last_used_is_saved_when_the_database_is_free(self) -> None:
        before = time.time()
        self.assertIsNotNone(self.auth.lookup_token(self.raw))
        self.assertGreaterEqual(self.stored_last_used_at(), before)


if __name__ == '__main__':
    unittest.main()
