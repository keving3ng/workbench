"""BENCH-141: a burst of connections must not stall behind the listen backlog."""

import select
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from workbench.server import Handler, WorkbenchServer
from workbench.store import Store

BURST_CLIENTS = 8
MAX_WAIT_SECONDS = 0.3
CLIENT_TIMEOUT_SECONDS = 10
STATUS_LINE_BYTES = 64
REQUEST = b'GET /links.js HTTP/1.1\r\nHost: test\r\nConnection: close\r\n\r\n'


class QuietHandler(Handler):
    def log_message(self, *_args: object) -> None:
        return


class ListenBacklog(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.server = WorkbenchServer(('127.0.0.1', 0), QuietHandler)
        self.addCleanup(self.server.server_close)
        self.server.store = Store(Path(self.directory.name) / 'db.sqlite')
        self.results: list[tuple[float, bytes]] = []

    def open_connection(self) -> socket.socket:
        """Start a connection without waiting for the server to accept it."""
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(client.close)
        client.setblocking(False)
        client.connect_ex(self.server.server_address)
        return client

    def fetch(self, client: socket.socket, started: float) -> None:
        select.select([], [client], [], CLIENT_TIMEOUT_SECONDS)
        client.settimeout(CLIENT_TIMEOUT_SECONDS)
        client.sendall(REQUEST)
        status_line = client.recv(STATUS_LINE_BYTES).split(b'\r\n', 1)[0]
        self.results.append((time.monotonic() - started, status_line))

    def test_bench_141_burst_of_connections_is_served_without_a_retry_stall(self) -> None:
        """On Linux a backlog of 5 makes two of eight clients wait a full second."""
        connections = [self.open_connection() for _ in range(BURST_CLIENTS)]
        started = time.monotonic()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        clients = [threading.Thread(target=self.fetch, args=(connection, started)) for connection in connections]
        for client in clients:
            client.start()
        for client in clients:
            client.join()
        self.assertEqual(len(self.results), BURST_CLIENTS)
        for waited, status_line in self.results:
            self.assertIn(b' 200 ', status_line)
            self.assertLess(waited, MAX_WAIT_SECONDS)


if __name__ == '__main__':
    unittest.main()
