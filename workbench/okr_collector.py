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
LOG = logging.getLogger('workbench.okr_collector')
STOP = threading.Event()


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
    rows = [row for row in collect.rows_for(collect.compute_snapshot()) if row['metric'] in due]
    return store.write_okr_history({'rows': rows}) if rows else 0


def run_forever(store: Store, tick_seconds: float) -> None:
    while True:
        try:
            LOG.info('OKR collection wrote %d sample rows', collect_once(store))
        except Exception:
            LOG.exception('OKR collection failed; retrying on the next tick')
        STOP.wait(tick_seconds)


def start(store: Store) -> threading.Thread | None:
    if not os.environ.get(TOKEN_ENV):
        LOG.info('OKR collection is off: %s is not set', TOKEN_ENV)
        return None
    tick_seconds = float(os.getenv(TICK_SECONDS_ENV, str(DEFAULT_TICK_SECONDS)))
    thread = threading.Thread(target=run_forever, args=(store, tick_seconds), name='okr-collector', daemon=True)
    thread.start()
    LOG.info('OKR collection started, tick %.0fs', tick_seconds)
    return thread
