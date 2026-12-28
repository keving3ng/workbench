import json
import sqlite3

from workbench.blockers import validate_blocker
from workbench.errors import require, string
from workbench.review_reasons import HUMAN_ACTOR

STOP_ACTION = 'Move the ticket back to Ready to resume it'
HOLD_CAUSE = 'user_input'
HOLD_REFUSAL = 'This ticket is on Kevin\'s hold, so it stays stopped until Kevin lifts it.'
HOLD_NEXT_ACTION = 'leave the ticket as it is; comment on it if Kevin should know something'


def ensure_kevin_hold_column(db: sqlite3.Connection) -> None:
    if 'kevin_hold' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
        db.execute('ALTER TABLE tasks ADD COLUMN kevin_hold TEXT')


def refuse_held_change(actor: str) -> None:
    require(actor == HUMAN_ACTOR, HOLD_REFUSAL, 403, HOLD_NEXT_ACTION)


def is_held(db: sqlite3.Connection, key: str) -> bool:
    return db.execute('SELECT 1 FROM tasks WHERE id=? AND kevin_hold IS NOT NULL', (key,)).fetchone() is not None


def hold_record(actor: str, now: float) -> str:
    return json.dumps({'placed_by': actor, 'placed_at': now}, sort_keys=True)


def hold_blocker(data: dict) -> dict:
    return validate_blocker({
        'cause': HOLD_CAUSE,
        'reason': string(data, 'reason', required=True, limit=50000),
        'resolution': {'owner': 'user', 'action': string(data, 'action', limit=2000) or STOP_ACTION},
    })
