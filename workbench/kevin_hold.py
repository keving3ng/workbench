import json
import sqlite3

from workbench.blockers import validate_blocker
from workbench.errors import require, string
from workbench.review_reasons import HUMAN_ACTOR

STOP_ACTION = 'Move the ticket back to Ready to resume it'
DENIED_ACTION = 'Move the ticket back to Ready to be asked again'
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


CARRY_OVER_MIGRATION = 'BENCH-309-carry-over'


def unrecorded_holds(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT id,project_id FROM tasks WHERE status='blocked' AND kevin_hold IS NULL "
        "AND json_extract(blocker,'$.resolution.owner')='user' "
        "AND json_extract(blocker,'$.resolution.action') IN (?,?) "
        "AND NOT EXISTS (SELECT 1 FROM events l WHERE l.task_id=tasks.id AND l.kind='kevin_hold_lifted' "
        'AND l.id > coalesce((SELECT max(u.id) FROM events u WHERE u.task_id=tasks.id '
        "AND u.kind IN ('updated','release') AND instr(u.body,?)),0))",
        (STOP_ACTION, DENIED_ACTION, '"blocker"'),
    ).fetchall()


def is_earlier_stop(blocker: object) -> bool:
    resolution = blocker.get('resolution') if isinstance(blocker, dict) else None
    return (isinstance(resolution, dict) and resolution.get('owner') == 'user'
            and resolution.get('action') in (STOP_ACTION, DENIED_ACTION))


def stop_parked_by_a_pause(db: sqlite3.Connection, task_id: str) -> dict | None:
    rows = db.execute(
        "SELECT kind,body FROM events WHERE task_id=? AND kind IN ('updated','claim','claim_resumed',"
        "'claim_recovered','release','kevin_hold_lifted') AND (kind!='updated' OR json_valid(body)) ORDER BY id DESC",
        (task_id,),
    )
    for row in rows:
        if row['kind'] != 'updated':
            return None
        change = json.loads(row['body'])
        if change.get('reason') == 'project resumed' or not {'status', 'blocker'} & change.keys():
            continue
        if change.get('reason') != 'project paused':
            return None
        blocker = change.get('previous_blocker')
        if blocker is not None:
            return blocker if is_earlier_stop(blocker) else None
    return None


def parked_stops(db: sqlite3.Connection) -> list[tuple[sqlite3.Row, dict]]:
    rows = db.execute(
        "SELECT id,project_id,labels FROM tasks WHERE status IN ('needs_spec','ready') AND kevin_hold IS NULL "
        "AND id IN (SELECT task_id FROM events WHERE kind='updated' AND json_valid(body) "
        "AND json_extract(body,'$.reason')='project paused')"
    ).fetchall()
    found = ((row, stop_parked_by_a_pause(db, row['id'])) for row in rows)
    return [(row, blocker) for row, blocker in found if blocker]


def hold_record(actor: str, now: float) -> str:
    return json.dumps({'placed_by': actor, 'placed_at': now}, sort_keys=True)


def hold_blocker(data: dict) -> dict:
    return validate_blocker({
        'cause': HOLD_CAUSE,
        'reason': string(data, 'reason', required=True, limit=50000),
        'resolution': {'owner': 'user', 'action': string(data, 'action', limit=2000) or STOP_ACTION},
    })
