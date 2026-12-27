import http.client
import json
import logging
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from workbench.claim_cache import locked, write_private
from workbench.mcp_calls import REPORT_BATCH_LIMIT

LOG = logging.getLogger('workbench.mcp')
REPORT_TIMEOUT_SECONDS = 2
CALLS_ROUTE = '/api/mcp/calls'
ENTRY_TYPES = {'report_id': str, 'day': str, 'tool': str, 'outcome': str, 'calls': int}
SAME_BUCKET = ('day', 'tool', 'outcome')


def valid_entry(entry: object) -> bool:
    return isinstance(entry, dict) and all(type(entry.get(key)) is kind for key, kind in ENTRY_TYPES.items())


def new_entry(tool: str, outcome: str) -> dict:
    day = time.strftime('%Y-%m-%d', time.gmtime())
    name = tool.encode('utf-8', 'replace').decode()
    return {'report_id': uuid.uuid4().hex, 'day': day, 'tool': name, 'outcome': outcome, 'calls': 1}


class DroppedReports:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> list[dict]:
        try:
            entries = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [entry for entry in entries if valid_entry(entry)] if isinstance(entries, list) else []

    def add(self, entry: dict) -> None:
        with locked(self.path):
            entries = self.load()
            for known in entries:
                if all(known[key] == entry[key] for key in SAME_BUCKET):
                    known['calls'] += entry['calls']
                    break
            else:
                entries.append(entry)
            write_private(self.path, entries)

    def remove(self, delivered: list[dict]) -> None:
        with locked(self.path):
            write_private(self.path, [entry for entry in self.load() if entry not in delivered])


class OutcomeReporter:
    def __init__(self, path: Path, send: Callable[..., object]) -> None:
        self.dropped = DroppedReports(path)
        self.send = send

    def report(self, tool: str, outcome: str, read_chars: int | None = None) -> None:
        entry = new_entry(tool, outcome)
        try:
            if self.dropped.load():
                self.dropped.add(entry)
                self.deliver_dropped()
            else:
                self.report_now(entry, read_chars)
        except (OSError, RuntimeError, ValueError, http.client.HTTPException) as error:
            LOG.warning('MCP call outcome not delivered for %s (%s): %s: %s',
                        tool, outcome, type(error).__name__, error)

    def report_now(self, entry: dict, read_chars: int | None) -> None:
        size = {} if read_chars is None else {'read_chars': read_chars}
        try:
            self.send('POST', CALLS_ROUTE, {**entry, **size}, timeout=REPORT_TIMEOUT_SECONDS)
        except (OSError, RuntimeError, ValueError, http.client.HTTPException):
            self.dropped.add(entry)
            raise

    def deliver_dropped(self) -> None:
        batch = self.dropped.load()[:REPORT_BATCH_LIMIT]
        self.send('POST', CALLS_ROUTE, {'reports': batch}, timeout=REPORT_TIMEOUT_SECONDS)
        self.dropped.remove(batch)
