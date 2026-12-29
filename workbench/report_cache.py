import logging
import threading
import time
from collections.abc import Callable

FRESH_SECONDS = 600
WARM_SECONDS = 300
LOG = logging.getLogger('workbench')


class ReportCache:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.building: dict[str, threading.Lock] = {}
        self.entries: dict[str, tuple[float, object]] = {}
        self.generation = 0
        self.fresh_seconds = 0

    def key_lock(self, key: str) -> threading.Lock:
        with self.lock:
            return self.building.setdefault(key, threading.Lock())

    def fresh(self, key: str) -> tuple[float, object] | None:
        with self.lock:
            entry = self.entries.get(key)
        return entry if entry and time.monotonic() - entry[0] < self.fresh_seconds else None

    def get(self, key: str, build: Callable[[], object]) -> object:
        entry = self.fresh(key)
        if entry:
            return entry[1]
        with self.key_lock(key):
            entry = self.fresh(key)
            return entry[1] if entry else self.rebuild(key, build)

    def rebuild(self, key: str, build: Callable[[], object]) -> object:
        with self.lock:
            generation = self.generation
        value = build()
        with self.lock:
            if generation == self.generation:
                self.entries[key] = (time.monotonic(), value)
        return value

    def warm(self, builds: dict[str, Callable[[], object]]) -> None:
        for key, build in builds.items():
            try:
                with self.key_lock(key):
                    self.rebuild(key, build)
            except Exception:
                LOG.exception('Report warming failed: %s', key)

    def clear(self) -> None:
        with self.lock:
            self.generation += 1
            self.entries.clear()


def keep_warm(warm: Callable[[], None]) -> threading.Thread:
    def run() -> None:
        pause = threading.Event()
        while True:
            warm()
            pause.wait(WARM_SECONDS)

    thread = threading.Thread(target=run, name='report-warmer', daemon=True)
    thread.start()
    return thread
