import json
import sqlite3
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime

from workbench.blockers import is_routine_check_back, shown_seconds
from workbench.errors import Problem, page_numbers, require, require_optional_choice
from workbench.filters import is_truthy
from workbench.paused import ACTIVE_PROJECTS, TASK_VISIBLE
from workbench.result_waits import WAITING_STATUS
from workbench.roadmap import OPEN_MILESTONES
from workbench.spend import ZONE, ZONE_NAME

KINDS = ('milestone', 'check_back', 'project_resume', 'schedule', 'follow_up')
MILESTONE_VISIBLE = (
    f'(project_id IN {ACTIVE_PROJECTS} OR project_id IS NULL AND ('
    'id NOT IN (SELECT milestone_id FROM milestone_projects) OR '
    f'id IN (SELECT milestone_id FROM milestone_projects WHERE project_id IN {ACTIVE_PROJECTS})))'
)
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


@dataclass(frozen=True)
class Range:
    first: str
    last: str

    def covers(self, day: str) -> bool:
        return (not self.first or day >= self.first) and (not self.last or day <= self.last)


def day_filter(filters: dict, name: str) -> str:
    raw = filters.get(name) or ''
    try:
        require(not raw or date.fromisoformat(raw).isoformat() == raw, f'{name} must be a date like 2027-01-31')
    except (TypeError, ValueError) as error:
        raise Problem(400, f'{name} must be a date like 2027-01-31') from error
    return raw


def range_of(filters: dict) -> Range:
    chosen = Range(day_filter(filters, 'from'), day_filter(filters, 'to'))
    require(not chosen.first or not chosen.last or chosen.first <= chosen.last, 'from must not be after to')
    return chosen


def local_minute(seconds: float) -> str:
    return datetime.fromtimestamp(shown_seconds(seconds), ZONE).isoformat(timespec='minutes')


def on_day(row: sqlite3.Row, kind: str, today: str) -> dict:
    due = date.fromisoformat(row['due']).isoformat()
    return {'kind': kind, 'id': row['id'], 'project_id': row['project_id'], 'title': row['title'], 'due': due,
            'overdue': due < today}


def at_time(row: sqlite3.Row, kind: str, now: float) -> dict:
    return {'kind': kind, 'id': row['id'], 'project_id': row['project_id'], 'title': row['title'],
            'due': local_minute(row['due']), 'overdue': row['due'] < now}


def milestone_dates(db: sqlite3.Connection, now: float, today: str) -> Iterator[dict]:
    for row in db.execute(
        'SELECT id,project_id,title,target_date AS due FROM milestones WHERE target_date IS NOT NULL '
        f'AND status IN (?,?) AND {MILESTONE_VISIBLE}', OPEN_MILESTONES,
    ):
        yield on_day(row, 'milestone', today)


def check_back_dates(db: sqlite3.Connection, now: float, today: str) -> Iterator[dict]:
    for status, column in (('blocked', 'blocker'), (WAITING_STATUS, 'waiting')):
        for row in db.execute(
            f"SELECT id,project_id,title,{column} AS wait,json_extract({column},'$.check_after') AS due FROM tasks "
            f"WHERE status=? AND json_valid({column}) AND json_extract({column},'$.check_after') IS NOT NULL "
            f'AND {TASK_VISIBLE}', (status,),
        ):
            routine = status == 'blocked' and is_routine_check_back(json.loads(row['wait']))
            yield {**at_time(row, 'check_back', now), 'status': status, **({'routine': True} if routine else {})}


def project_resume_dates(db: sqlite3.Connection, now: float, today: str) -> Iterator[dict]:
    for row in db.execute("SELECT id,id AS project_id,name AS title,resume_on AS due FROM projects "
                          "WHERE status='paused' AND resume_on<>''"):
        yield on_day(row, 'project_resume', today)


def schedule_dates(db: sqlite3.Connection, now: float, today: str) -> Iterator[dict]:
    for row in db.execute(
        'SELECT id,project_id,title,next_run_at AS due FROM schedules '
        f"WHERE status='enabled' AND enabled=1 AND next_run_at IS NOT NULL AND project_id IN {ACTIVE_PROJECTS}"
    ):
        yield at_time(row, 'schedule', now)


def follow_up_dates(db: sqlite3.Connection, now: float, today: str) -> Iterator[dict]:
    for row in db.execute(
        'SELECT key AS id,project_id,title,due,source FROM follow_ups '
        f'WHERE done=0 AND project_id IN {ACTIVE_PROJECTS}'
    ):
        yield {**on_day(row, 'follow_up', today), 'source': row['source']}


SOURCES = dict(zip(KINDS, (milestone_dates, check_back_dates, project_resume_dates, schedule_dates, follow_up_dates),
                   strict=True))


def report(db: sqlite3.Connection, filters: dict, now: float) -> dict:
    kind = filters.get('kind') or None
    require_optional_choice(kind, KINDS, 'kind')
    chosen = range_of(filters)
    limit, offset = page_numbers(filters, DEFAULT_LIMIT, MAX_LIMIT)
    today = datetime.fromtimestamp(now, ZONE).date().isoformat()
    found = [row for name in KINDS if kind in (None, name) for row in SOURCES[name](db, now, today)
             if chosen.covers(row['due'][:10])]
    shown = found if is_truthy(filters.get('include_routine')) else [row for row in found if not row.get('routine')]
    shown.sort(key=lambda row: (not row['overdue'], row['due'], row['id']))
    counts = Counter(row['kind'] for row in shown)
    end = offset + limit
    return {
        'today': today,
        'timezone': ZONE_NAME,
        'items': shown[offset:end],
        'total': len(shown),
        'next_offset': end if end < len(shown) else None,
        'counts': {name: counts[name] for name in KINDS},
        'routine_check_backs_hidden': len(found) - len(shown),
    }
