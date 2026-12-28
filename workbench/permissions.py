import re
import secrets
import sqlite3
import time

from workbench.errors import require, require_choice

GRANTABLE_ACTIONS = (
    'browse_site', 'merge', 'push', 'release', 'deploy', 'publish_update', 'db_migration',
    'copy_live_data', 'read_connected_service', 'factory_fix',
)
ALWAYS_ASK_ACTIONS = (
    'jonas_install', 'access_or_secret', 'money_or_player_data', 'delete_data', 'first_publish',
    'product_direction',
)
ACTIONS = GRANTABLE_ACTIONS + ALWAYS_ASK_ACTIONS
EFFECTS = ('allow', 'deny')
TARGET_PATTERN = re.compile(r'[a-z0-9][a-z0-9._/-]{0,79}')
TEXT_LIMITS = {'question': 2000, 'words': 2000, 'source': 300}
OPTIONAL_LIMITS = {'conditions': 600, 'contradicts': 300}
ANSWERS = {'allow': 'yes', 'deny': 'no'}


def ensure_permissions_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS permissions (
        id TEXT PRIMARY KEY,
        action TEXT NOT NULL,
        target TEXT NOT NULL,
        effect TEXT NOT NULL,
        conditions TEXT NOT NULL,
        question TEXT NOT NULL,
        words TEXT NOT NULL,
        source TEXT NOT NULL,
        contradicts TEXT NOT NULL,
        said_at REAL NOT NULL,
        status TEXT NOT NULL,
        proposed_by TEXT NOT NULL,
        decided_by TEXT NOT NULL,
        created_at REAL NOT NULL,
        decided_at REAL)''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS permissions_one_active
        ON permissions(action, target) WHERE status = 'active' ''')


def checked_target(value: object) -> str:
    require(isinstance(value, str) and TARGET_PATTERN.fullmatch(value) is not None,
            'target must be one exact lowercase name (letters, digits, . _ / -), with no wildcard')
    return value


def checked_text(data: dict, field: str, limit: int, needed: bool) -> str:
    value = data.get(field) or ''
    require(isinstance(value, str) and len(value) <= limit, f'{field} must be text of at most {limit} characters')
    require(not needed or value.strip() != '', f'{field} is required')
    return value


def checked_said_at(value: object, now: float) -> float:
    require(isinstance(value, int | float) and not isinstance(value, bool) and 0 < value <= now,
            'said_at must be the epoch seconds when Kevin said it, not in the future')
    return float(value)


def validate_rule(data: dict, now: float) -> dict:
    action, effect = data.get('action'), data.get('effect')
    require_choice(action, ACTIONS, 'action')
    require_choice(effect, EFFECTS, 'effect')
    require(effect == 'deny' or action in GRANTABLE_ACTIONS,
            f'{action} is always asked, so it cannot have an allow rule')
    rule = {'action': action, 'effect': effect, 'target': checked_target(data.get('target')),
            'said_at': checked_said_at(data.get('said_at'), now)}
    rule.update({field: checked_text(data, field, limit, True) for field, limit in TEXT_LIMITS.items()})
    rule.update({field: checked_text(data, field, limit, False) for field, limit in OPTIONAL_LIMITS.items()})
    return rule


def read_rule(db: sqlite3.Connection, rule_id: str) -> dict:
    row = db.execute('SELECT * FROM permissions WHERE id = ?', (rule_id,)).fetchone()
    require(row is not None, f'Permission {rule_id} not found', 404)
    return dict(row)


def add_pending(db: sqlite3.Connection, data: dict, actor: str) -> dict:
    now = time.time()
    rule = {
        **validate_rule(data, now), 'id': f'PERM-{secrets.token_hex(6).upper()}',
        'status': 'pending', 'proposed_by': actor, 'decided_by': '', 'created_at': now,
    }
    columns = ','.join(rule)
    marks = ','.join('?' for _ in rule)
    db.execute(f'INSERT INTO permissions({columns}) VALUES({marks})', tuple(rule.values()))
    return read_rule(db, rule['id'])


def active_rule(db: sqlite3.Connection, action: str, target: str) -> dict | None:
    row = db.execute(
        "SELECT * FROM permissions WHERE action = ? AND target = ? AND status = 'active'", (action, target),
    ).fetchone()
    return None if row is None else dict(row)


def set_status(db: sqlite3.Connection, rule_id: str, status: str, actor: str) -> None:
    db.execute('UPDATE permissions SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?',
               (status, actor, time.time(), rule_id))


def confirm_rule(db: sqlite3.Connection, rule_id: str, actor: str) -> dict:
    rule = read_rule(db, rule_id)
    require(rule['status'] == 'pending', f'Permission {rule_id} is {rule["status"]}, not pending', 409)
    current = active_rule(db, rule['action'], rule['target'])
    outdated = current is not None and (
        current['said_at'] > rule['said_at']
        or (current['said_at'] == rule['said_at'] and current['effect'] == 'deny')
    )
    if current is not None and not outdated:
        set_status(db, current['id'], 'superseded', actor)
    set_status(db, rule_id, 'superseded' if outdated else 'active', actor)
    return read_rule(db, rule_id)


def revoke_rule(db: sqlite3.Connection, rule_id: str, actor: str) -> dict:
    rule = read_rule(db, rule_id)
    require(rule['status'] in ('pending', 'active'), f'Permission {rule_id} is already {rule["status"]}', 409)
    set_status(db, rule_id, 'revoked', actor)
    return read_rule(db, rule_id)


def lookup(db: sqlite3.Connection, action: str, target: str) -> dict:
    known = action in ACTIONS and TARGET_PATTERN.fullmatch(target) is not None
    rule = active_rule(db, action, target) if known else None
    if rule is None:
        return {'answer': 'ask', 'rule': None}
    shown = {key: rule[key] for key in (
        'id', 'action', 'target', 'effect', 'conditions', 'question', 'words', 'said_at', 'source', 'contradicts',
    )}
    return {'answer': ANSWERS[rule['effect']], 'rule': shown}


def listed(db: sqlite3.Connection, status: str) -> list[dict]:
    rows = db.execute('SELECT * FROM permissions WHERE status = ? ORDER BY said_at, id', (status,)).fetchall()
    return [dict(row) for row in rows]
