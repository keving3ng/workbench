import json
import sqlite3
from datetime import UTC, datetime, timedelta

from workbench.blockers import is_release_wait


def blocker_key(blocker: dict) -> tuple:
    reason = ' '.join(str(blocker['reason']).casefold().split())
    dependency = blocker['resolution'].get('task_id')
    if dependency:
        return 'dependency', dependency
    if 'configuration_change_required' in reason and 'does not preserve the existing container environment' in reason:
        return 'configuration_change_required', 'container environment'
    return blocker.get('cause'), reason


def status_change(body: str) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def report(db: sqlite3.Connection) -> dict:
    today = datetime.now(UTC).date()
    days = {(today - timedelta(days=n)).isoformat(): [0, 0] for n in reversed(range(7))}
    events = db.execute(
        """SELECT task_id, kind, body, date(created_at,'unixepoch') FROM events
           WHERE kind IN ('dispatch','updated','release','claim','claim_resumed','claim_recovered')
           AND task_id IN (SELECT task_id FROM events WHERE kind='dispatch' AND created_at >= unixepoch(?))
           ORDER BY id""", (min(days),)
    )
    last = {}
    started = {}
    for task, kind, body, day in events:
        if kind == 'dispatch':
            started.setdefault(task, day)
            continue
        if kind.startswith('claim'):
            if task in started:
                last.pop(task, None)
                started.pop(task)
            continue
        change = status_change(body)
        status = change.get('status')
        blocker = change.get('blocker')
        named = isinstance(blocker, dict) and blocker.get('reason') and isinstance(blocker.get('resolution'), dict)
        merged = status == 'blocked' and named and is_release_wait(blocker)
        if status == 'blocked' and named and not merged:
            key = blocker_key(blocker)
            start = started.pop(task, None)
            if start in days:
                days[start][0] += int(last.get(task) == key)
                days[start][1] += 1
            last[task] = key
        elif merged or status in ('done', 'cancelled', 'review') or kind == 'release':
            started.pop(task, None)
            last.pop(task, None)
    daily = [{'day': day, 'repeats': n if total else None, 'observed': total} for day, (n, total) in days.items()]
    observed = sum(row['observed'] for row in daily)
    repeats = sum(row['repeats'] or 0 for row in daily)
    return {'repeats': repeats if observed else None, 'observed': observed, 'daily': daily}
