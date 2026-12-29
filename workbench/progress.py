import json
import sqlite3
from dataclasses import dataclass

from workbench.blockers import COMMIT_PATTERN
from workbench.commits import KEY_CHARS, same_commit
from workbench.dashboard import CLAIM_KINDS
from workbench.review_reasons import HUMAN_ACTOR

CONFIRMED_VIA = 'confirmed_release'
SHOWN_COMMIT_CHARS = 12
NOT_RECORDED = 'not recorded'
LIVE = 'live'
GONE = 'no longer live'
PARTLY = 'partly live'
UNKNOWN = 'live state unknown'
LANDED_STATES = {'in_effect': LIVE, 'partly_removed': PARTLY, 'removed': GONE, 'unknown': UNKNOWN}
FINISHED = ('done', 'cancelled')
WORK_EVENTS = """SELECT id,kind,actor,body,created_at,project_id FROM events WHERE task_id=? AND json_valid(body)
    AND (kind IN ('task_delivered','auto_done')
         OR (kind IN ('created','updated','release') AND body LIKE '%finished_live%')) ORDER BY id"""
RELEASES = """SELECT release_id,commit_sha,covers,removed,landed,reported_by,reported_at FROM live_releases
    WHERE project_id=? AND voided_at IS NULL ORDER BY id"""


@dataclass(frozen=True)
class Fact:
    name: str
    by: str
    at: float
    source: str
    commits: tuple[str, ...] = ()
    project: str = ''


def names_commit(listed: str, commit: str) -> bool:
    return commit[:KEY_CHARS] in listed and any(same_commit(commit, known) for known in json.loads(listed))


def releases_in_effect(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    kept: list[sqlite3.Row] = []
    places: dict[str, int] = {}
    for row in rows:
        head = row['commit_sha'][:KEY_CHARS]
        place = places.get(head, len(kept))
        if place < len(kept) and same_commit(kept[place]['commit_sha'], row['commit_sha']):
            del kept[place + 1:]
        else:
            places[head] = len(kept)
        kept.append(row)
    return kept


def release_state(rows: list[sqlite3.Row], commit: str) -> tuple[str, sqlite3.Row] | None:
    state = None
    for row in releases_in_effect(rows):
        if names_commit(row['covers'], commit):
            state = (LIVE, row)
        if names_commit(row['removed'], commit):
            state = (GONE, row)
    if state is None and any(names_commit(row['covers'], commit) for row in rows):
        return GONE, rows[-1]
    return state


def commit_is_live(db: sqlite3.Connection, project: str, commit: str) -> bool:
    state = release_state(db.execute(RELEASES, (project,)).fetchall(), commit)
    return state is not None and state[0] == LIVE


def release_fact(db: sqlite3.Connection, checked: Fact) -> Fact | None:
    if not checked.commits:
        return None
    rows = db.execute(RELEASES, (checked.project,)).fetchall()
    states = [release_state(rows, commit) for commit in checked.commits]
    found = next((state for state in states if state is None or state[0] == GONE), states[0])
    if found is None:
        return None
    name, row = found
    return Fact(name, row['reported_by'], row['reported_at'], f"release:{row['release_id']}", checked.commits)


def readable_landed(named: object) -> bool:
    if not isinstance(named, dict) or named.get('state') not in tuple(LANDED_STATES):
        return False
    commits = named.get('commits')
    return (isinstance(commits, list) and bool(commits)
            and all(isinstance(item, str) and COMMIT_PATTERN.match(item) for item in commits))


def landed_fact(db: sqlite3.Connection, task: dict) -> Fact | None:
    if task['status'] in FINISHED:
        return None
    running = releases_in_effect(db.execute(RELEASES, (task['project_id'],)).fetchall())[-1:]
    if not running or running[0]['landed'] is None:
        return None
    row = running[0]
    named = json.loads(row['landed']).get(task['id'])
    if named is None:
        return None
    return Fact(LANDED_STATES[named['state']], row['reported_by'], row['reported_at'],
                f"release:{row['release_id']}", tuple(named['commits']))


def release_with_landed(work: Fact | None, release: Fact | None, landed: Fact | None) -> Fact | None:
    if landed is None:
        return release
    if work is None:
        return landed
    live = release is not None and release.name == LIVE
    delivered = any(same_commit(commit, known) for commit in work.commits for known in landed.commits)
    return landed if live or delivered else release


def commit_ids(values: list) -> tuple[str, ...]:
    cleaned = [value.strip().lower() for value in values if isinstance(value, str)]
    return tuple(value for value in cleaned if COMMIT_PATTERN.match(value))


def delivery_fact(event: sqlite3.Row, body: dict) -> Fact:
    name = 'merged' if body.get('default_branch') else 'built'
    return Fact(name, event['actor'], event['created_at'], f"delivery:{event['id']}",
                commit_ids([body.get('commit_sha')]), event['project_id'])


def wait_fact(event: sqlite3.Row, body: dict) -> Fact | None:
    condition = ((body.get('blocker') or {}).get('resolution') or {}).get('condition') or {}
    if condition.get('kind') != 'finished_live':
        return None
    return Fact('merged', condition.get('set_by') or event['actor'], event['created_at'],
                f"release_wait:{event['id']}", commit_ids([condition['commit']]), condition['project'])


def recorded_work(db: sqlite3.Connection, task_id: str) -> tuple[Fact | None, Fact | None]:
    work, confirmed = None, None
    for event in db.execute(WORK_EVENTS, (task_id,)):
        body = json.loads(event['body'])
        if event['kind'] == 'task_delivered':
            work = delivery_fact(event, body)
        elif event['kind'] != 'auto_done':
            work = wait_fact(event, body) or work
        elif body.get('via') == CONFIRMED_VIA:
            commits = commit_ids(body.get('commits') or []) or (work.commits if work else ())
            confirmed = Fact('confirmed', event['actor'], event['created_at'], f"confirmation:{event['id']}",
                             commits, event['project_id'])
    return work, confirmed


def still_confirmed(task: dict, work: Fact | None, confirmed: Fact | None) -> bool:
    if confirmed is None or task['status'] != 'done' or (task['completed_at'] or 0) > confirmed.at:
        return False
    if work is None or work.at <= confirmed.at:
        return True
    return any(same_commit(commit, checked) for commit in work.commits for checked in confirmed.commits)


def claim_holders(db: sqlite3.Connection, task_id: str) -> set[str]:
    marks = ','.join('?' * len(CLAIM_KINDS))
    rows = db.execute(f'SELECT kind,actor,body FROM events WHERE task_id=? AND kind IN ({marks})',
                      (task_id, *CLAIM_KINDS))
    return {json.loads(row['body'])['new_owner'] if row['kind'] == 'claim_transferred' else row['actor']
            for row in rows}


def shown_fact(fact: Fact, trust: str) -> dict:
    shown = {'fact': fact.name, 'by': fact.by, 'at': fact.at, 'source': fact.source,
             'commit': fact.commits[0][:SHOWN_COMMIT_CHARS] if fact.commits else '', 'trust': trust}
    return {key: value for key, value in shown.items() if value}


def stage_name(work: Fact | None, release: Fact | None, confirmed: bool, trust: str) -> str:
    if release is not None and release.name == LIVE:
        return 'confirmed' if confirmed else 'live, not confirmed'
    if release is not None and release.name == PARTLY:
        return PARTLY
    base = work.name if work else 'merged'
    if release is not None:
        return f'{base}, {release.name}'
    return base if trust == 'recorded' else f'{base}, {trust}'


def stage(db: sqlite3.Connection, task: dict) -> dict:
    work, confirmed = recorded_work(db, task['id'])
    landed = landed_fact(db, task)
    if work is None and confirmed is None and landed is None:
        return {'stage': NOT_RECORDED}
    holds = still_confirmed(task, work, confirmed)
    checked = confirmed if holds or work is None else work
    release = release_with_landed(work, None if checked is None else release_fact(db, checked), landed)
    holders = claim_holders(db, task['id'])

    def trust(fact: Fact) -> str:
        proven = fact.by == HUMAN_ACTOR or (fact.name not in ('built', 'merged') and fact.by not in holders)
        return 'recorded' if proven else 'reported'

    live = release is not None and release.name == LIVE
    facts = [fact for fact in (work, release, confirmed if holds and live else None) if fact is not None]
    return {'stage': stage_name(work, release, holds, trust(work) if work else 'recorded'),
            'stage_from': [shown_fact(fact, trust(fact)) for fact in facts]}
