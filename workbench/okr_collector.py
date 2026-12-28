import importlib.util
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType

from workbench.store import Store

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
TOKEN_ENV = 'GITHUB_ACTIONS_READ_TOKEN'
TICK_SECONDS_ENV = 'OKR_COLLECT_SECONDS'
DEFAULT_TICK_SECONDS = 3600.0
RETRY_AFTER_FAILURE_SECONDS = 300.0
STALLED_AFTER_SECONDS = 10800.0
EVERY_RUN_METRIC = 'pickup_seconds_p50'
LOG = logging.getLogger('workbench.okr_collector')
STOP = threading.Event()
HEALTH: dict[str, str | None] = {'last_error': None, 'github_read': None}


def load_script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name.removesuffix('.py'), SCRIPTS / name)
    if spec is None or spec.loader is None:
        raise ImportError(f'cannot load {name} from {SCRIPTS}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def collect_once(store: Store, now: datetime | None = None) -> int:
    collect = load_script('okr_collect.py')
    due = collect.due_metrics(store.read_okr_history(), now or datetime.now(timezone.utc))
    if not due:
        return 0
    rows = collect.rows_for(collect.compute_snapshot())
    return store.write_okr_history({'rows': rows}) if rows else 0


def health(rows: list[dict], now: float) -> dict[str, str | float | bool | None]:
    last = max((row['recorded_at'] for row in rows if row['metric'] == EVERY_RUN_METRIC), default=None)
    stalled = last is None or now - last > STALLED_AFTER_SECONDS
    return {**HEALTH, 'last_data_at': last, 'stalled': stalled}


def describe(error: Exception) -> str:
    return f"{type(error).__name__} {getattr(error, 'code', '')}".strip()


def read_github_once() -> None:
    try:
        load_script('okr_github.py').read_one_run()
    except Exception as error:
        LOG.exception('GitHub read at start failed')
        HEALTH.update(github_read=describe(error))
        return
    HEALTH.update(github_read='ok')


def collect_and_record(store: Store, tick_seconds: float) -> float:
    try:
        written = collect_once(store)
    except Exception as error:
        LOG.exception('OKR collection failed; retrying soon')
        HEALTH.update(last_error=describe(error))
        return min(tick_seconds, RETRY_AFTER_FAILURE_SECONDS)
    LOG.info('OKR collection wrote %d sample rows', written)
    HEALTH.update(last_error=None)
    return tick_seconds


def run_forever(store: Store, tick_seconds: float) -> None:
    read_github_once()
    while not STOP.wait(collect_and_record(store, tick_seconds)):
        pass


def start(store: Store) -> threading.Thread | None:
    if not os.environ.get(TOKEN_ENV):
        LOG.info('OKR collection is off: %s is not set', TOKEN_ENV)
        return None
    tick_seconds = float(os.getenv(TICK_SECONDS_ENV, str(DEFAULT_TICK_SECONDS)))
    thread = threading.Thread(target=run_forever, args=(store, tick_seconds), name='okr-collector', daemon=True)
    thread.start()
    LOG.info('OKR collection started, tick %.0fs', tick_seconds)
    return thread
