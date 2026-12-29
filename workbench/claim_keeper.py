import http.client
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import NamedTuple

LOG = logging.getLogger(__name__)
RENEW_EVERY_SECONDS = 600
IDLE_LIMIT_SECONDS = 4 * 3600
DEFAULT_LEASE_SECONDS = 1800
UNUSED_CLAIM_LIMIT = 4


class Held(NamedTuple):
    token: str
    lease_seconds: int
    used_at: float
    used: bool = False


class ClaimKeeper:
    def __init__(self, request: Callable[..., object], clock: Callable[[], float] = time.time) -> None:
        self.request = request
        self.clock = clock
        self.held: dict[str, Held] = {}
        self.lock = threading.Lock()

    def note(self, name: str, data: dict, result: dict) -> None:
        with self.lock:
            now = self.clock()
            for key in (data.get('id'), data.get('task_id')):
                held = self.held.get(str(key).upper())
                if held:
                    self.held[str(key).upper()] = held._replace(used_at=now, used=True)
            if name in ('claim', 'heartbeat'):
                self._hold(result, data, now)
            elif name == 'next_task':
                self._drop(result.get('completed_task'))
                self._hold(result.get('next_task'), data, now)
            elif name in ('release', 'transfer_claim'):
                self._drop(data)
            elif name in ('update_task', 'submit_for_review', 'complete') and result.get('status') != 'in_progress':
                self._drop(result)

    def refuse_hoarding(self, key: object) -> None:
        with self.lock:
            unused = sorted(held for held, claim in self.held.items() if not claim.used)
        if str(key).upper() not in unused and len(unused) >= UNUSED_CLAIM_LIMIT:
            raise RuntimeError(
                f'You hold {len(unused)} claims with nothing recorded on them: {", ".join(unused)}. Claim a ticket '
                'when you start it. Record progress on one of these or release it, then claim again.'
            )

    def drop(self, key: str) -> None:
        with self.lock:
            self.held.pop(key.upper(), None)

    def _hold(self, task: dict | None, data: dict, now: float) -> None:
        if not task or not task.get('id') or not task.get('claim_token'):
            return
        key = str(task['id']).upper()
        previous = self.held.get(key)
        fallback = previous.lease_seconds if previous else DEFAULT_LEASE_SECONDS
        used = bool(previous and previous.used and previous.token == task['claim_token'])
        self.held[key] = Held(task['claim_token'], data.get('lease_seconds') or fallback, now, used)

    def _drop(self, task: dict | None) -> None:
        if task and task.get('id'):
            self.held.pop(str(task['id']).upper(), None)

    def renew_due(self) -> None:
        with self.lock:
            oldest = self.clock() - IDLE_LIMIT_SECONDS
            self.held = {key: held for key, held in self.held.items() if held.used_at > oldest}
            due = list(self.held.items())
        for key, held in due:
            self._renew(key, held)

    def _renew(self, key: str, held: Held) -> None:
        body = {'lease_seconds': max(held.lease_seconds, DEFAULT_LEASE_SECONDS)}
        try:
            self.request('POST', f'/api/tasks/{key}/heartbeat', body, claim_token=held.token)
        except (RuntimeError, OSError, ValueError, http.client.HTTPException, sqlite3.Error) as error:
            LOG.warning('could not renew the claim on %s: %s', key, error)
            if str(error).startswith('HTTP 4'):
                self._forget(key, held.token)

    def _forget(self, key: str, token: str) -> None:
        with self.lock:
            if key in self.held and self.held[key].token == token:
                del self.held[key]

    def run(self, stop: threading.Event) -> None:
        while not stop.wait(RENEW_EVERY_SECONDS):
            self.renew_due()
