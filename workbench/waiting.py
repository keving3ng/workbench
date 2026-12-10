"""Long-poll for claimable work so idle agents can wait cheaply instead of re-querying task lists."""
import time
from collections.abc import Callable
from typing import Protocol

MAX_WAIT_SECONDS = 300
DEFAULT_WAIT_SECONDS = 60
POLL_INTERVAL_SECONDS = 2.0
RECOVERABLE_REASONS = ('lease_expired', 'priority_stalled')  # no_progress claims are surfaced to humans, not claimable
SUMMARY_FIELDS = ('id', 'project_id', 'title', 'status', 'priority', 'complexity', 'work_type')


class WorkSource(Protocol):
    """The part of Store that long-polling reads."""
    def ready_queue(self, filters: dict) -> dict: ...

    def interrupted_tasks(self, filters: dict) -> dict: ...


def wait_seconds_from(query: dict) -> float:
    """Parse timeout_s from a query, clamped to 0..MAX_WAIT_SECONDS."""
    raw = query.get('timeout_s', DEFAULT_WAIT_SECONDS)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = DEFAULT_WAIT_SECONDS
    return max(0.0, min(float(MAX_WAIT_SECONDS), value))


def summarize(tasks: list[dict]) -> list[dict]:
    return [{field: task.get(field) for field in SUMMARY_FIELDS} for task in tasks]


def claimable_work(store: WorkSource, project_id: str) -> tuple[list[dict], list[dict]]:
    """Ready (dependency-safe) and interrupted tasks, summarized."""
    filters = {'project_id': project_id, 'limit': 20} if project_id else {'limit': 20}
    ready = store.ready_queue(filters)['items']
    interrupted = [
        task
        for task in store.interrupted_tasks(filters)['items']
        if task.get('interruption_reason') in RECOVERABLE_REASONS
    ]
    return summarize(ready), summarize(interrupted)


def wait_for_work(
        store: WorkSource, query: dict, clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep
) -> dict:
    """Return as soon as ready or interrupted work exists, or after timeout_s with found=False."""
    project_id = query.get('project_id') or None
    timeout = wait_seconds_from(query)
    started = clock()
    while True:
        ready, interrupted = claimable_work(store, project_id)
        waited = round(clock() - started, 1)
        if ready or interrupted:
            return {'found': True, 'ready': ready, 'interrupted': interrupted, 'waited_seconds': waited}
        if waited >= timeout:
            return {
                'found': False,
                'ready': [],
                'interrupted': [],
                'waited_seconds': waited,
                'advice': (
                    'Nothing claimable. End your turn and back off (5 -> 15 -> 60 minutes) before checking again.'
                ),
            }
        sleep(min(POLL_INTERVAL_SECONDS, max(0.0, timeout - waited)))
