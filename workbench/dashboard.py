"""Homepage dashboard aggregates (BENCH-151).

One read builds every chart series from tasks and task events, so the browser never sees raw events.
Days are local calendar days for the caller's UTC offset (``tz`` in minutes east of UTC).
"""
import json
import re
import sqlite3
import threading
import time

from workbench.errors import Problem, require

DAY = 86400
THROUGHPUT_DAYS = 30
CYCLE_WEEKS = 12
HEATMAP_DAYS = 182
ACTIVITY_DAYS = 7
TOP_SERIES = 7
CLAIM_KINDS = ('claim', 'claim_recovered', 'claim_resumed', 'claim_transferred')
WIP_STATES = ('in_progress', 'blocked', 'review', 'ready', 'needs_spec')
CYCLE_BUCKETS = (
    ('< 1h', 3600),
    ('1–4h', 4 * 3600),
    ('4–24h', DAY),
    ('1–3d', 3 * DAY),
    ('3–7d', 7 * DAY),
    ('> 7d', None),
)
CACHE_SECONDS = 30
OTHER = 'other'
MAX_OFFSET_MINUTES = 14 * 60
CACHE_ENTRIES = 64
# BENCH-165: agent runs are grouped by family so one-ticket coordinator names never reach the key.
AGENT_FAMILIES = (('bullpen', 'bullpen'), ('claude-mac', 'claude-mac'), ('codex', 'codex'), ('claude', 'claude'))
TICKET_SUFFIX = re.compile(r'([-_.][A-Za-z][A-Za-z0-9]*-\d+)+$')


def offset_minutes(value: object) -> int:
    """The caller's UTC offset in minutes east of UTC (browsers report the negated getTimezoneOffset())."""
    try:
        offset = int(value or 0)
    except (TypeError, ValueError) as parse_error:
        raise Problem(400, 'tz must be a UTC offset in minutes') from parse_error
    require(-MAX_OFFSET_MINUTES <= offset <= MAX_OFFSET_MINUTES, 'tz must be between -840 and 840 minutes')
    return offset


def day_index(timestamp: float, offset_seconds: int) -> int:
    return int((timestamp + offset_seconds) // DAY)


def day_label(index: int) -> str:
    return time.strftime('%Y-%m-%d', time.gmtime(index * DAY))


def percentile(sorted_values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile of an ascending list."""
    if not sorted_values:
        return None
    rank = max(1, -(-len(sorted_values) * fraction // 1))
    return round(sorted_values[int(rank) - 1], 1)


def top_keys(totals: dict[str, int]) -> list[str]:
    """The busiest series, in name order so a key keeps its colour while the set is stable."""
    ranked = sorted(totals, key=lambda key: (-totals[key], key))[:TOP_SERIES]
    return sorted(ranked)


class Window:
    """The day range one dashboard read covers."""

    def __init__(self, now: float, offset_minutes: int) -> None:
        self.offset = offset_minutes * 60
        self.today = day_index(now, self.offset)
        self.now = now

    def start(self, days: int) -> float:
        """Epoch seconds at the start of the local day ``days - 1`` days before today."""
        return (self.today - days + 1) * DAY - self.offset

    def days(self, count: int) -> list[int]:
        return list(range(self.today - count + 1, self.today + 1))

    def index(self, timestamp: float) -> int:
        return day_index(timestamp, self.offset)


def stacked(window: Window, rows: list[tuple[str, float]]) -> dict:
    """Per-day counts of (series key, timestamp) rows over the throughput window, top series plus other."""
    totals: dict[str, int] = {}
    for key, _ in rows:
        totals[key] = totals.get(key, 0) + 1
    keys = top_keys(totals)
    days = window.days(THROUGHPUT_DAYS)
    position = {day: i for i, day in enumerate(days)}
    series = {key: [0] * len(days) for key in [*keys, OTHER]}
    for key, timestamp in rows:
        slot = position.get(window.index(timestamp))
        if slot is not None:
            series[key if key in series else OTHER][slot] += 1
    if not any(series[OTHER]):
        series.pop(OTHER)
    return {
        'days': [day_label(day) for day in days],
        'series': [{'key': key, 'counts': counts, 'total': sum(counts)} for key, counts in series.items()],
    }


def throughput_and_flow(db: sqlite3.Connection, scope: tuple[str, tuple], window: Window) -> tuple[dict, dict]:
    clause, params = scope
    since = window.start(THROUGHPUT_DAYS)
    done = [
        (row[0], row[1])
        for row in db.execute(
            f"SELECT project_id, completed_at FROM tasks WHERE status='done' AND completed_at>=? {clause}",
            (since, *params),
        )
    ]
    created_rows = db.execute(f'SELECT created_at FROM tasks WHERE created_at>=? {clause}', (since, *params))
    created = [row[0] for row in created_rows]
    throughput = stacked(window, done)
    days = window.days(THROUGHPUT_DAYS)
    position = {day: i for i, day in enumerate(days)}
    created_counts = [0] * len(days)
    for timestamp in created:
        slot = position.get(window.index(timestamp))
        if slot is not None:
            created_counts[slot] += 1
    done_counts = [sum(item['counts'][i] for item in throughput['series']) for i in range(len(days))]
    flow = {
        'days': throughput['days'],
        'created': created_counts,
        'done': done_counts,
        'net': sum(created_counts) - sum(done_counts),
    }
    return throughput, flow


def cycle_time(db: sqlite3.Connection, scope: tuple[str, tuple], window: Window) -> dict:
    """Claim to done per week (median, p90) and a duration histogram over the same weeks."""
    clause, params = scope
    since = window.start(CYCLE_WEEKS * 7)
    kinds = ','.join('?' * len(CLAIM_KINDS))
    rows = db.execute(
        f"""SELECT t.completed_at, (SELECT max(e.created_at) FROM events e WHERE e.task_id=t.id
            AND e.kind IN ({kinds}) AND e.created_at<=t.completed_at) AS claimed_at
            FROM tasks t WHERE t.status='done' AND t.completed_at>=? {clause.replace('project_id', 't.project_id')}""",
        (*CLAIM_KINDS, since, *params),
    ).fetchall()
    weeks: list[list[float]] = [[] for _ in range(CYCLE_WEEKS)]
    buckets = [0] * len(CYCLE_BUCKETS)
    for completed_at, claimed_at in rows:
        if claimed_at is None:
            continue
        seconds = max(0.0, completed_at - claimed_at)
        age = (window.today - window.index(completed_at)) // 7
        if 0 <= age < CYCLE_WEEKS:
            weeks[CYCLE_WEEKS - 1 - age].append(seconds)
        buckets[next(i for i, (_, limit) in enumerate(CYCLE_BUCKETS) if limit is None or seconds < limit)] += 1
    week_items = []
    for i, values in enumerate(weeks):
        values.sort()
        start = window.today - (CYCLE_WEEKS - i) * 7 + 1
        week_items.append(
            {
                'start': day_label(start),
                'count': len(values),
                'median_seconds': percentile(values, 0.5),
                'p90_seconds': percentile(values, 0.9),
            }
        )
    return {
        'weeks': week_items,
        'distribution': [
            {'label': label, 'count': count} for (label, _), count in zip(CYCLE_BUCKETS, buckets, strict=True)
        ],
    }


def blocked_owner(blocker: str | None) -> str:
    try:
        data = json.loads(blocker) if blocker else None
    except ValueError:
        data = None
    owner = ((data or {}).get('resolution') or {}).get('owner') if isinstance(data, dict) else None
    if owner in ('user', 'shared'):
        return 'user'
    if owner == 'agent':
        return 'agent'
    return 'other'


def work_in_progress(db: sqlite3.Connection, scope: tuple[str, tuple]) -> dict:
    clause, params = scope
    counts = dict.fromkeys(WIP_STATES, 0)
    for status, count in db.execute(f'SELECT status, count(*) FROM tasks WHERE 1=1 {clause} GROUP BY status', params):
        if status in counts:
            counts[status] = count
    owners = {'user': 0, 'agent': 0, 'other': 0}
    for (blocker,) in db.execute(f"SELECT blocker FROM tasks WHERE status='blocked' {clause}", params):
        owners[blocked_owner(blocker)] += 1
    return {'counts': counts, 'blocked_by_owner': owners}


def project_activity(db: sqlite3.Connection, project_id: str | None, window: Window) -> list[dict]:
    """Projects that moved in the last week: tickets done and events recorded, busiest first."""
    since = window.start(ACTIVITY_DAYS)
    rows = db.execute(
        """SELECT p.id, p.name,
            (SELECT count(*) FROM tasks t WHERE t.project_id=p.id AND t.status='done' AND t.completed_at>=?) AS done,
            (SELECT count(*) FROM events e WHERE e.project_id=p.id AND e.created_at>=?) AS events
            FROM projects p WHERE (? IS NULL OR p.id=?)""",
        (since, since, project_id, project_id),
    ).fetchall()
    items = [{'project_id': r[0], 'name': r[1], 'done': r[2], 'events': r[3]} for r in rows if r[2] or r[3]]
    return sorted(items, key=lambda item: (-item['done'], -item['events'], item['project_id']))


def agent_runs(db: sqlite3.Connection, scope: tuple[str, tuple], window: Window) -> dict:
    """Runs per day by agent: each claim starts a run; a dispatch without a claim by its coordinator counts too."""
    clause, params = scope
    rows = db.execute(
        f"""SELECT kind, actor, body, created_at FROM events WHERE kind IN ('claim','dispatch')
            AND created_at>=? {clause}""",
        (window.start(THROUGHPUT_DAYS), *params),
    ).fetchall()
    runs = []
    for kind, actor, body, created_at in rows:
        if kind == 'dispatch':
            try:
                meta = json.loads(body)
            except ValueError:
                meta = None
            coordinator = meta.get('coordinator') if isinstance(meta, dict) else None
            if not coordinator or coordinator == actor:
                continue
            actor = coordinator
        runs.append((agent_family(actor), created_at))
    return stacked(window, runs)


def agent_family(actor: str) -> str:
    """The agent family behind an actor name: a known prefix, else the name without trailing ticket ids."""
    name = (actor or '').strip().lower()
    for prefix, family in AGENT_FAMILIES:
        if name.startswith(prefix):
            return family
    return TICKET_SUFFIX.sub('', name) or OTHER


def heatmap(db: sqlite3.Connection, scope: tuple[str, tuple], window: Window) -> dict:
    clause, params = scope
    days = window.days(HEATMAP_DAYS)
    position = {day: i for i, day in enumerate(days)}
    counts = [0] * len(days)
    for (timestamp,) in db.execute(
        f"SELECT completed_at FROM tasks WHERE status='done' AND completed_at>=? {clause}",
        (window.start(HEATMAP_DAYS), *params),
    ):
        slot = position.get(window.index(timestamp))
        if slot is not None:
            counts[slot] += 1
    return {'start': day_label(days[0]), 'counts': counts}


def build(db: sqlite3.Connection, project_id: str | None, now: float, offset_minutes: int) -> dict:
    window = Window(now, offset_minutes)
    scope = ('AND project_id=?', (project_id,)) if project_id else ('', ())
    throughput, flow = throughput_and_flow(db, scope, window)
    return {
        'project_id': project_id,
        'generated_at': now,
        'tz_offset_minutes': offset_minutes,
        'throughput': throughput,
        'flow': flow,
        'cycle_time': cycle_time(db, scope, window),
        'wip': work_in_progress(db, scope),
        'projects': project_activity(db, project_id, window),
        'agents': agent_runs(db, scope, window),
        'heatmap': heatmap(db, scope, window),
    }


class DashboardCache:
    """Keeps one answer per (project, offset) until an event lands or CACHE_SECONDS pass."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.entries: dict[tuple, tuple[float, int, dict]] = {}

    def get(self, key: tuple, marker: int, now: float) -> dict | None:
        with self.lock:
            entry = self.entries.get(key)
        if entry and entry[1] == marker and now - entry[0] < CACHE_SECONDS:
            return entry[2]
        return None

    def put(self, key: tuple, marker: int, now: float, value: dict) -> None:
        with self.lock:
            if len(self.entries) > CACHE_ENTRIES:
                self.entries.clear()
            self.entries[key] = (now, marker, value)
