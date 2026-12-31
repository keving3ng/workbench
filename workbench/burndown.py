import functools
import math
import random
import sqlite3
import statistics
import threading
from bisect import bisect_left, bisect_right, insort
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from itertools import accumulate, count, islice, repeat
from operator import attrgetter, itemgetter, mul

from workbench.blockers import stored_blocker
from workbench.dashboard import CLAIM_KINDS, DAY, blocked_owner, day_index, day_label
from workbench.release_waits import release_wait_ids

HISTORY_DAYS = 42
HALF_LIFE_DAYS = 14
RUNS = 500
SEED = 153
CAP_DAYS = 365
CHUNK_DAYS = 32
PICK_CACHE_SIZE = HISTORY_DAYS + 1
SIMULATION_CACHE_SIZE = 1024
REPLAY_CACHE_SIZE = 64
BULK_SIZE = 5
BULK_SECONDS = 600
DEFAULT_POINTS = 1.0
OPEN_STATES = ('needs_spec', 'ready', 'in_progress', 'waiting_for_results', 'blocked', 'review')
NIGHT_HOURS = range(0, 7)
FAST_FLOOR_SECONDS = 60
WEEK_DAYS = 7
MONTH_DAYS = 30
PERIODS = (('today', 1), ('week', WEEK_DAYS), ('month', MONTH_DAYS))
MILESTONE_STEPS = ((100, 10), (500, 50), (5000, 100))
MILESTONE_STEP_MAX = 1000
REPEAT_MIN = 2
REPLAY_DAYS = 30
MIN_SCORED = 3
MIN_MATCHES = 3
CAP_QUANTILE = 0.9
CAP_MULTIPLE = 3
OUTLIER_MULTIPLE = 4
OUTLIER_MIN_DAYS = 5
URGENT = (0, 1)
WANTED = (0, 1, 2)
QUEUE_CLASSES = {'urgent': URGENT, 'ready': WANTED, 'blocked': WANTED, 'blocked_user': WANTED,
                 'blocked_other': WANTED, 'all': WANTED}
GROWING_QUEUES = ('urgent', 'ready', 'all')
UNITS = ('complexity', 'usage', 'count')
USAGE_TABLE = 'agent_run_loop'
SIZE_GROUPS = (('project_id', 'work_type', 'priority'), ('project_id', 'work_type'), ('project_id',),
               ('work_type', 'priority'))


@dataclass
class Ticket:
    id: str
    project_id: str
    title: str
    status: str
    complexity: int | None
    created_at: float
    completed_at: float | None
    blocker: str | None
    active: bool
    size: float = 0.0
    estimated: bool = False
    counted: bool = True
    claimed_at: float | None = None
    claimed_by: str | None = None
    priority: int = 2
    work_type: str = 'planned'
    usage: float | None = None
    created_day: int = 0
    done_day: int | None = None
    waits_for_release: bool = False


@dataclass
class Facts:
    tickets: list[Ticket]
    blocked_counts: dict[str, int] = field(default_factory=dict)
    excluded: dict[str, int] = field(default_factory=dict)
    before_today: tuple[tuple, ...] = ()


def finish_time(ticket: Ticket) -> float:
    return math.inf if ticket.completed_at is None else ticket.completed_at


@dataclass
class SizeGroup:
    group_of: Callable[[Ticket], object]
    least: int
    known: dict[object, list[int]] = field(default_factory=dict)

    def medians(self) -> dict[object, float]:
        return {key: (values[(len(values) - 1) // 2] + values[len(values) // 2]) / 2
                for key, values in self.known.items() if len(values) >= self.least}


@dataclass
class Sizing:
    unit: str
    tables: list[tuple[Callable[[Ticket], object], dict[object, float]]] = field(default_factory=list)
    per_point: float = 1.0

    def of(self, ticket: Ticket) -> float:
        if self.unit == 'count':
            return 1.0
        if ticket.complexity is not None:
            return ticket.complexity * self.per_point
        for group_of, table in self.tables:
            size = table.get(group_of(ticket))
            if size:
                return size * self.per_point
        return DEFAULT_POINTS * self.per_point


class Sizer:
    def __init__(self, tickets: list[Ticket], method: 'Method') -> None:
        self.tickets = tickets
        self.method = method
        self.unsized = [t for t in tickets if t.complexity is None]
        self.scale: tuple[str, float] | None = None
        self.upcoming = deque(sorted((t for t in tickets if t.status == 'done'), key=finish_time))
        self.measured: list[Ticket] = []
        groups = SIZE_GROUPS if method.learned else (('project_id',),)
        self.groups = [SizeGroup(attrgetter(*fields), MIN_MATCHES if method.learned else 1) for fields in groups]
        self.groups.append(SizeGroup(lambda ticket: None, 1))

    def learn(self, ticket: Ticket) -> None:
        if ticket.usage:
            self.measured.append(ticket)
        if ticket.complexity is not None:
            for group in self.groups:
                insort(group.known.setdefault(group.group_of(ticket), []), ticket.complexity)

    def advance(self, before: float | None = None) -> Sizing:
        while self.upcoming and (before is None or finish_time(self.upcoming[0]) < before):
            self.learn(self.upcoming.popleft())
        if self.method.unit == 'count':
            sizing = Sizing('count')
        else:
            sizing = Sizing('complexity', [(group.group_of, group.medians()) for group in self.groups])
        if self.method.unit == 'usage' and len(self.measured) >= MIN_MATCHES:
            points = sum(sizing.of(t) for t in self.measured)
            sizing = replace(sizing, unit='usage', per_point=sum(t.usage for t in self.measured) / points)
        scale = (sizing.unit, sizing.per_point)
        for ticket in self.unsized if scale == self.scale else self.tickets:
            ticket.size = sizing.of(ticket)
            ticket.estimated = ticket.complexity is None and sizing.unit != 'count'
        if sizing.unit == 'usage':
            for ticket in self.measured:
                ticket.size = ticket.usage
        self.scale = scale
        return sizing


def size_tickets(tickets: list[Ticket], method: 'Method') -> str:
    return Sizer(tickets, method).advance().unit


def bulk_closed(tickets: list[Ticket]) -> set[str]:
    unclaimed = sorted(
        (t for t in tickets if t.status == 'done' and t.completed_at is not None and t.claimed_at is None),
        key=lambda t: t.completed_at,
    )
    bursts: list[list[Ticket]] = []
    for ticket in unclaimed:
        if bursts and ticket.completed_at - bursts[-1][-1].completed_at <= BULK_SECONDS:
            bursts[-1].append(ticket)
        else:
            bursts.append([ticket])
    return {t.id for burst in bursts if len(burst) >= BULK_SIZE for t in burst}


def task_ids_with(db: sqlite3.Connection, sql: str, params: tuple = ()) -> set[str]:
    return {row[0] for row in db.execute(sql, params)}


def attach_claims(db: sqlite3.Connection, tickets: dict[str, Ticket]) -> None:
    kinds = ','.join('?' * len(CLAIM_KINDS))
    rows = db.execute(
        f'SELECT task_id, created_at, actor FROM events WHERE kind IN ({kinds}) AND task_id IS NOT NULL ORDER BY id',
        CLAIM_KINDS,
    )
    for task_id, created_at, actor in rows:
        ticket = tickets.get(task_id)
        if ticket is None or ticket.completed_at is None or created_at > ticket.completed_at:
            continue
        ticket.claimed_at, ticket.claimed_by = created_at, actor


def attach_usage(db: sqlite3.Connection, tickets: dict[str, Ticket]) -> None:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (USAGE_TABLE,)).fetchone():
        return
    rows = db.execute(f'SELECT task_id, sum(turns) FROM {USAGE_TABLE} WHERE task_id IS NOT NULL GROUP BY task_id')
    for task_id, turns in rows:
        ticket = tickets.get(task_id)
        if ticket is not None and ticket.status == 'done' and turns:
            ticket.usage = float(turns)


def load(db: sqlite3.Connection, project_id: str | None, clock: 'Clock') -> Facts:
    clause, params = ('AND t.project_id=?', (project_id,)) if project_id else ('', ())
    rows = db.execute(
        f"""SELECT t.id, t.project_id, t.title, t.status, t.complexity, t.created_at, t.completed_at, t.blocker,
            coalesce(p.status, 'active') = 'active' OR t.project_id = ? AS active, t.priority, t.work_type
            FROM tasks t LEFT JOIN projects p ON p.id = t.project_id WHERE 1=1 {clause}""",
        (project_id, *params),
    ).fetchall()
    tickets = {row[0]: Ticket(*row[:8], active=bool(row[8]), priority=row[9], work_type=row[10]) for row in rows}
    for key in release_wait_ids(db) & tickets.keys():
        tickets[key].waits_for_release = True
    attach_claims(db, tickets)
    attach_usage(db, tickets)
    retroactive = task_ids_with(db, "SELECT task_id FROM events WHERE kind='completed_retroactively'")
    reevaluated = task_ids_with(
        db, "SELECT task_id FROM events WHERE kind='auto_done' AND json_extract(body,'$.via')='reevaluation'"
    )
    parents = task_ids_with(db, 'SELECT DISTINCT parent_id FROM tasks WHERE parent_id IS NOT NULL')
    values = list(tickets.values())
    bulk = bulk_closed(values)
    excluded = {'cancelled': 0, 'retroactive': 0, 'bulk': 0, 'umbrella': 0}
    for ticket in values:
        ticket.created_day = clock.day(ticket.created_at)
        if ticket.status == 'done' and ticket.completed_at is not None:
            ticket.done_day = clock.day(ticket.completed_at)
        reason = exclusion(ticket, retroactive, reevaluated | bulk, parents)
        if reason:
            ticket.counted = False
            excluded[reason] += 1
    size_tickets(values, SHIPPED)
    blocked = dict(
        db.execute(
            """SELECT task_id, count(*) FROM events WHERE kind='updated' AND json_extract(body,'$.status')='blocked'
            GROUP BY task_id"""
        ).fetchall()
    )
    return Facts(values, {key: count for key, count in blocked.items() if key in tickets}, excluded,
                 known_before_today(values, clock))


def exclusion(ticket: Ticket, retroactive: set[str], bulk: set[str], parents: set[str]) -> str | None:
    if ticket.id in parents:
        return 'umbrella'
    if ticket.status == 'cancelled':
        return 'cancelled'
    if ticket.status != 'done':
        return None
    if ticket.id in retroactive:
        return 'retroactive'
    if ticket.id in bulk:
        return 'bulk'
    return None


@dataclass
class Clock:
    now: float
    offset: int

    @property
    def today(self) -> int:
        return day_index(self.now, self.offset)

    def start_of(self, day: int) -> int:
        return day * DAY - self.offset

    def day(self, timestamp: float) -> int:
        return day_index(timestamp, self.offset)

    def hour(self, timestamp: float) -> int:
        return int((timestamp + self.offset) % DAY // 3600)


class Timeline:
    def __init__(self, tickets: list[Ticket]) -> None:
        self.first = min((t.created_day for t in tickets if t.counted), default=math.inf)
        self.done: dict[int | None, list[Ticket]] = {}
        self.created: dict[int, list[Ticket]] = {}
        for ticket in tickets:
            if ticket.counted:
                self.done.setdefault(ticket.done_day, []).append(ticket)
                if ticket.active:
                    self.created.setdefault(ticket.created_day, []).append(ticket)

    def days(self, today: int, skip: frozenset[int]) -> list[int]:
        if self.first == math.inf:
            return []
        return [day for day in range(max(today - HISTORY_DAYS, self.first), today) if day not in skip]

    def finished(self, today: int, skip: frozenset[int] = frozenset(),
                 priorities: tuple[int, ...] | None = None) -> list[tuple[float, float]]:
        totals = []
        for day in self.days(today, skip):
            points, tickets = 0.0, 0
            for ticket in self.done.get(day, ()):
                if priorities is None or ticket.priority in priorities:
                    points += ticket.size
                    tickets += 1
            totals.append((points, float(tickets)))
        return totals

    def arrived(self, today: int, skip: frozenset[int], priorities: tuple[int, ...]) -> list[float]:
        totals = []
        for day in self.days(today, skip):
            points = 0.0
            for ticket in self.created.get(day, ()):
                if ticket.priority in priorities and ticket.done_day not in skip:
                    points += ticket.size
            totals.append(points)
        return totals


def weights(count: int) -> list[float]:
    return [0.5 ** ((count - 1 - i) / HALF_LIFE_DAYS) for i in range(count)]


def weighted_mean(values: list[float], weight: list[float]) -> float:
    total = sum(weight)
    return sum(v * w for v, w in zip(values, weight, strict=True)) / total if total else 0.0


def nearest_rank(sorted_days: list[float], fraction: float) -> int | None:
    value = sorted_days[max(1, math.ceil(len(sorted_days) * fraction)) - 1]
    return None if value == math.inf else int(value)


def first_reach(peaks: list[float], target: float) -> float:
    if target <= 0:
        return 0
    index = bisect_left(peaks, target)
    return math.inf if index >= len(peaks) else index + 1


class DayPicks:
    def __init__(self, day_count: int, seed: int) -> None:
        cum_weights = list(accumulate(weights(day_count)))
        draws = map(mul, iter(random.Random(seed).random, None), repeat(cum_weights[-1]))
        self.indexes = map(bisect_right, repeat(cum_weights), draws, repeat(0), repeat(day_count - 1))
        self.chunks: list[itemgetter] = []
        self.lock = threading.Lock()

    def chunk(self, position: int) -> itemgetter:
        with self.lock:
            while len(self.chunks) <= position:
                self.chunks.append(itemgetter(*islice(self.indexes, CHUNK_DAYS)))
            return self.chunks[position]

    def stream(self) -> Iterator[itemgetter]:
        for position in count():
            yield self.chunks[position] if position < len(self.chunks) else self.chunk(position)


@functools.lru_cache(maxsize=PICK_CACHE_SIZE)
def day_picks(day_count: int, seed: int) -> DayPicks:
    return DayPicks(day_count, seed)


def sample_path(chunks: Iterator[itemgetter], values: tuple[float, ...], goal: float) -> list[float]:
    path = list(accumulate(next(chunks)(values)))
    while path[-1] < goal and len(path) < CAP_DAYS:
        path += islice(accumulate(next(chunks)(values), initial=path[-1]), 1, None)
    return path[:CAP_DAYS]


def sample_paths(chunks: Iterator[itemgetter], done: tuple[float, ...], net: tuple[float, ...],
                 goal: float) -> tuple[list[float], list[float]]:
    done_path: list[float] = [0.0]
    net_path: list[float] = [0.0]
    peaks: list[float] = [0.0]
    while len(done_path) <= CAP_DAYS and (done_path[-1] < goal or peaks[-1] < goal):
        pick = next(chunks)
        done_path += islice(accumulate(pick(done), initial=done_path[-1]), 1, None)
        gained = list(islice(accumulate(pick(net), initial=net_path[-1]), 1, None))
        net_path += gained
        peaks += islice(accumulate(gained, max, initial=peaks[-1]), 1, None)
    return done_path[1:CAP_DAYS + 1], peaks[1:CAP_DAYS + 1]


def simulate(days: list[tuple[float, float]], targets: dict[str, float], arrivals: bool = True,
             runs: int = RUNS, seed: int = SEED) -> dict:
    return simulate_inputs(tuple(days), tuple(targets.items()), arrivals, runs, seed)


@functools.lru_cache(maxsize=SIMULATION_CACHE_SIZE)
def simulate_inputs(days: tuple[tuple[float, float], ...], target_items: tuple[tuple[str, float], ...], arrivals: bool,
                    runs: int, seed: int) -> dict:
    targets = dict(target_items)
    chunks = day_picks(len(days), seed).stream()
    done = tuple([day[0] for day in days])
    net = tuple([day[0] - day[1] for day in days])
    goal = max(targets.values(), default=0)
    smallest = min(targets.values(), default=0)
    results: dict[str, dict[str, list[float]]] = {key: {'alone': [], 'arrivals': []} for key in targets}
    stuck = 0
    for run in range(runs):
        if not arrivals or stuck * 2 > runs:
            paths = [sample_path(chunks, done, goal) for _ in range(run, runs)]
            for key, target in targets.items():
                results[key]['alone'] += [first_reach(path, target) for path in paths]
                results[key]['arrivals'] += [math.inf] * len(paths)
            break
        done_path, net_peaks = sample_paths(chunks, done, net, goal)
        stuck += first_reach(net_peaks, smallest) == math.inf
        for key, target in targets.items():
            results[key]['alone'].append(first_reach(done_path, target))
            results[key]['arrivals'].append(first_reach(net_peaks, target))
    summary: dict[str, dict[str, list[int | None]]] = {}
    for key, scenarios in results.items():
        summary[key] = {}
        for name, values in scenarios.items():
            values.sort()
            summary[key][name] = [nearest_rank(values, 0.5), nearest_rank(values, 0.85)]
    return summary


@dataclass(frozen=True)
class Method:
    key: str
    label: str
    simulated: bool = False
    learned: bool = False
    cap: str | None = None
    class_speed: bool = False
    startable: bool = False
    unit: str = 'complexity'
    keep_outliers: bool = False


TODAY = Method('today', 'BENCH-153 (today): simulated futures, one median size', simulated=True)
BY_UNIT = {
    'complexity': TODAY,
    'usage': Method('usage', 'Simulated, sized by recorded agent turns (complexity until calibrated)', simulated=True,
                    unit='usage'),
    'count': Method('count', 'Simulated, every ticket counts as one', simulated=True, unit='count'),
}
METHODS = (
    *BY_UNIT.values(),
    Method('mean', 'Points / recency-weighted speed, no simulation'),
    Method('cap_p90', 'Simulated, record days capped at the 90th percentile', simulated=True, cap='p90'),
    Method('cap_x3', 'Simulated, record days capped at 3x the median busy day', simulated=True, cap='x3'),
    Method('learned', 'Simulated, sizes learned from similar finished tickets', simulated=True, learned=True),
    Method('class', 'Simulated, speed from the same priorities only', simulated=True, class_speed=True),
    Method('startable', 'Simulated, only work agents can start', simulated=True, startable=True),
    Method('combined', 'Simulated, capped (p90), learned sizes, startable work', simulated=True, cap='p90',
           learned=True, startable=True),
)
SHIPPED = TODAY


@dataclass
class Queue:
    tickets: int = 0
    points: float = 0.0
    estimated: int = 0

    def add(self, ticket: Ticket) -> None:
        self.tickets += 1
        self.points += ticket.size
        self.estimated += ticket.estimated


def waiting(ticket: Ticket, now: float) -> str | None:
    if ticket.status != 'blocked':
        return None
    if blocked_owner(ticket.blocker) == 'user':
        return 'person'
    if ticket.waits_for_release:
        return 'release'
    check = (stored_blocker(ticket.blocker) or {}).get('check_after')
    return 'date' if isinstance(check, int | float) and check > now else None


def startable(ticket: Ticket, now: float) -> bool:
    return ticket.status != 'needs_spec' and waiting(ticket, now) is None


def queues(facts: Facts, now: float) -> tuple[dict[str, Queue], dict[str, int]]:
    found = {key: Queue() for key in QUEUE_CLASSES}
    left = {'p3': 0, 'person': 0, 'date': 0, 'release': 0}
    for ticket in facts.tickets:
        if not ticket.active or ticket.status not in ('ready', 'blocked') or not ticket.counted:
            continue
        if ticket.priority not in WANTED:
            left['p3'] += 1
            continue
        wait = waiting(ticket, now)
        if wait == 'release':
            left['release'] += 1
            continue
        if ticket.status == 'ready':
            found['ready'].add(ticket)
            if ticket.priority in URGENT:
                found['urgent'].add(ticket)
        else:
            found['blocked'].add(ticket)
            found['blocked_user' if blocked_owner(ticket.blocker) == 'user' else 'blocked_other'].add(ticket)
        if wait:
            left[wait] += 1
        else:
            found['all'].add(ticket)
    return found, left


def cap_value(values: list[float], rule: str | None) -> float:
    busy = sorted(v for v in values if v > 0)
    if not rule or not busy:
        return math.inf
    if rule == 'p90':
        return busy[max(1, math.ceil(len(busy) * CAP_QUANTILE)) - 1]
    return CAP_MULTIPLE * float(statistics.median(busy))


@dataclass
class Pace:
    done: float
    days: list[tuple[float, float]]
    arrived: float = 0.0


def capped(values: list[float], rule: str | None) -> list[float]:
    cap = cap_value(values, rule)
    return [min(value, cap) for value in values]


def outlier_days(past: list[tuple[float, float]], today: int, method: Method) -> frozenset[int]:
    busy = [tickets for _, tickets in past if tickets > 0]
    if method.keep_outliers or len(busy) < OUTLIER_MIN_DAYS:
        return frozenset()
    limit = OUTLIER_MULTIPLE * statistics.median(busy)
    first = today - len(past)
    return frozenset(first + index for index, (_, tickets) in enumerate(past) if tickets > limit)


def done_pace(timeline: Timeline, today: int, method: Method,
              priorities: tuple[int, ...]) -> tuple[Pace, frozenset[int]]:
    past = timeline.finished(today)
    skip = outlier_days(past, today, method)
    if skip or method.class_speed:
        past = timeline.finished(today, skip, priorities if method.class_speed else None)
    days = capped([points for points, _ in past], method.cap)
    return Pace(weighted_mean(days, weights(len(days))), [(points, 0.0) for points in days]), skip


def class_pace(timeline: Timeline, today: int, method: Method, priorities: tuple[int, ...]) -> Pace:
    speed, skip = done_pace(timeline, today, method, priorities)
    arrived = capped(timeline.arrived(today, skip, priorities), method.cap)
    speed.arrived = weighted_mean(arrived, weights(len(arrived)))
    return speed


def estimate(method: Method, points: float, speed: Pace) -> int | None:
    if points <= 0:
        return 0
    if speed.done <= 0:
        return None
    if method.simulated:
        return simulate(speed.days, {'q': points}, False)['q']['alone'][0]
    return max(1, math.ceil(points / speed.done - 1e-9))


def safe_days(points: float, speed: Pace) -> int | None:
    return simulate(speed.days, {'q': points}, False)['q']['alone'][1]


def date_of(clock: Clock, days: int | None) -> str | None:
    return None if days is None else day_label(clock.today + max(days, 1) - 1)


def projection(clock: Clock, facts: Facts, method: Method, errors: dict) -> dict:
    found, left = queues(facts, clock.now)
    timeline = Timeline(facts.tickets)
    paces = {priorities: class_pace(timeline, clock.today, method, priorities) for priorities in (URGENT, WANTED)}
    out = {}
    for key, queue in found.items():
        priorities = QUEUE_CLASSES[key]
        speed = paces[priorities]
        item = {'tickets': queue.tickets, 'points': round(queue.points, 1), 'estimated': queue.estimated,
                'error_days': errors.get(priorities)}
        if not queue.tickets:
            item['state'] = 'empty'
        elif speed.done <= 0:
            item['state'] = 'no_history'
        else:
            days = estimate(method, queue.points, speed)
            growing = key in GROWING_QUEUES and speed.arrived >= speed.done
            item.update({'state': 'growing' if growing else 'ok', 'days': days,
                         'points_per_day': round(speed.done, 2), 'arrivals_per_day': round(speed.arrived, 2)})
            if not growing:
                safe = safe_days(queue.points, speed)
                item.update({'date': date_of(clock, days), 'safe_days': safe, 'safe_date': date_of(clock, safe)})
        out[key] = item
    every = timeline.finished(clock.today)
    skip = outlier_days(every, clock.today, method)
    past = timeline.finished(clock.today, skip) if skip else every
    weight = weights(len(past))
    first = clock.today - len(every)
    return {
        'queues': out,
        'left_out': left,
        'speed': {
            'points_per_day': round(paces[WANTED].done, 2),
            'arrivals_per_day': round(paces[WANTED].arrived, 2),
            'tickets_per_day': round(weighted_mean([d[1] for d in past], weight), 2) if past else 0.0,
            'history_days': len(past),
            'active_days': sum(1 for d in past if d[0]),
            'outlier_days': [{'day': day_label(day), 'tickets': int(every[day - first][1])} for day in sorted(skip)],
        },
    }


@dataclass
class PastForecast:
    day: int
    tickets: int
    points: float
    forecast: int | None
    sizing: Sizing


def past_forecasts(tickets: list[Ticket], clock: Clock, method: Method, priorities: tuple[int, ...],
                   days: int = REPLAY_DAYS) -> list[PastForecast]:
    forecasts = []
    sizer = Sizer(tickets, method)
    timeline = Timeline(tickets)
    wanted = [t for t in tickets if t.counted and t.active and t.priority in priorities
              and finish_time(t) >= clock.start_of(clock.today - days)
              and (not method.startable or t.completed_at is not None or startable(t, clock.now))]
    for day in range(clock.today - days, clock.today):
        as_of = clock.start_of(day)
        sizing = sizer.advance(as_of)
        queue = [t for t in wanted if t.created_day < day and finish_time(t) >= as_of]
        points = sum(t.size for t in queue)
        forecast = estimate(method, points, done_pace(timeline, day, method, priorities)[0]) if queue else None
        forecasts.append(PastForecast(day, len(queue), points, forecast, sizing))
    return forecasts


def score(forecasts: list[PastForecast], tickets: list[Ticket], clock: Clock,
          priorities: tuple[int, ...]) -> list[dict]:
    records = []
    finished = sorted((t for t in tickets if t.counted and t.priority in priorities and t.status == 'done'
                       and t.completed_at is not None), key=finish_time)
    for past in forecasts:
        day, forecast = past.day, past.forecast
        actual = None
        running = 0.0
        for ticket in islice(finished, bisect_left(finished, clock.start_of(day), key=finish_time), None):
            running += past.sizing.of(ticket)
            if running >= past.points - 1e-9:
                actual = clock.day(ticket.completed_at) - day + 1
                break
        elapsed = clock.today - day
        error, late = None, False
        if forecast is not None and actual is not None:
            error = abs(forecast - actual)
        elif forecast is not None and forecast <= elapsed:
            error, late = elapsed + 1 - forecast, True
        records.append({'day': day_label(day), 'tickets': past.tickets, 'points': round(past.points, 1),
                        'forecast': forecast, 'actual': actual, 'error': error, 'late': late})
    return records


def replay(facts: Facts, clock: Clock, method: Method, priorities: tuple[int, ...],
           days: int = REPLAY_DAYS) -> list[dict]:
    return score(past_forecasts(facts.tickets, clock, method, priorities, days), facts.tickets, clock, priorities)


def typical_error(records: list[dict]) -> float | None:
    errors = [r['error'] for r in records if r['error'] is not None]
    return float(statistics.median(errors)) if len(errors) >= MIN_SCORED else None


def known_before_today(tickets: list[Ticket], clock: Clock) -> tuple[tuple, ...]:
    midnight = clock.start_of(clock.today)
    rows = []
    for t in tickets:
        if t.created_day >= clock.today:
            continue
        if t.completed_at is not None and t.completed_at >= midnight:
            status, completed_at, usage, done_day = 'open', None, None, None
        else:
            status = 'done' if t.status == 'done' else 'open'
            completed_at, usage, done_day = t.completed_at, t.usage, t.done_day
        rows.append((t.id, t.project_id, '', status, t.complexity, t.created_at, completed_at, None, t.active, 0.0,
                     False, t.counted, None, None, t.priority, t.work_type, usage, t.created_day, done_day))
    return tuple(rows)


def replay_error(facts: Facts, clock: Clock, method: Method, priorities: tuple[int, ...]) -> float | None:
    if method.startable:
        return typical_error(replay(facts, clock, method, priorities))
    forecasts = remembered_forecasts(facts.before_today, clock.today, clock.offset, method, priorities)
    return typical_error(score(forecasts, facts.tickets, clock, priorities))


@functools.lru_cache(maxsize=REPLAY_CACHE_SIZE)
def remembered_forecasts(rows: tuple[tuple, ...], today: int, offset: int, method: Method,
                         priorities: tuple[int, ...]) -> list[PastForecast]:
    clock = Clock(today * DAY - offset, offset)
    return past_forecasts([Ticket(*row) for row in rows], clock, method, priorities)


def done_totals(facts: Facts, clock: Clock) -> list[dict]:
    done = [t for t in facts.tickets if t.status == 'done']
    days = [(clock.day(t.completed_at) if t.completed_at is not None else None, t.size) for t in done]

    def total(first: int | None, last: int) -> tuple[int, float]:
        picked = [size for day, size in days if (first is None or (day is not None and day >= first))
                  and (day is None or day <= last)]
        return len(picked), round(sum(picked), 1)

    periods = []
    for key, length in PERIODS:
        start = clock.today - length + 1
        now_count, now_points = total(start, clock.today)
        before_count, before_points = total(start - length, start - 1)
        periods.append({'key': key, 'days': length, 'tickets': now_count, 'points': now_points,
                        'previous_tickets': before_count, 'previous_points': before_points})
    all_count, all_points = total(None, clock.today)
    before_count, before_points = total(None, clock.today - MONTH_DAYS)
    periods.append({'key': 'all', 'days': None, 'tickets': all_count, 'points': all_points,
                    'previous_tickets': before_count, 'previous_points': before_points})
    return periods


def unit_errors(facts: Facts, clock: Clock) -> dict[str, float | None]:
    calibrated = size_tickets(facts.tickets, BY_UNIT['usage']) == 'usage'
    return {unit: replay_error(facts, clock, BY_UNIT[unit], WANTED) if unit != 'usage' or calibrated
            else None for unit in UNITS}


def most_accurate(errors: dict[str, float | None]) -> Method:
    scored = [unit for unit in UNITS if errors[unit] is not None]
    return BY_UNIT[min(scored, key=lambda unit: errors[unit])] if scored else SHIPPED


def recent_pace(facts: Facts, clock: Clock, included: set[str]) -> Pace:
    method = most_accurate(unit_errors(facts, clock))
    size_tickets(facts.tickets, method)
    selected = Facts([ticket for ticket in facts.tickets if ticket.id in included])
    return class_pace(Timeline(selected.tickets), clock.today, method, WANTED)


def build(db: sqlite3.Connection, project_id: str | None, now: float, offset_minutes: int,
          method: Method | None = None) -> dict:
    clock = Clock(now, offset_minutes * 60)
    facts = load(db, project_id, clock)
    scores = unit_errors(facts, clock) if method is None else {}
    method = method or most_accurate(scores)
    errors = {URGENT: replay_error(facts, clock, method, URGENT),
              WANTED: scores[method.unit] if scores else replay_error(facts, clock, method, WANTED)}
    unit = size_tickets(facts.tickets, method)
    result = projection(clock, facts, method, errors)
    estimated = sum(1 for t in facts.tickets if t.active and t.status in OPEN_STATES and t.estimated)
    result.update(
        {
            'done': done_totals(facts, clock),
            'fun': fun_stats(facts, clock, result['speed']),
            'method': {
                'key': method.key,
                'unit': unit,
                'unit_errors': scores,
                'usage_tickets': sum(1 for t in facts.tickets if t.usage),
                'learned': method.learned,
                'cap': method.cap,
                'outlier_multiple': None if method.keep_outliers else OUTLIER_MULTIPLE,
                'history_days': HISTORY_DAYS,
                'half_life_days': HALF_LIFE_DAYS,
                'replay_days': REPLAY_DAYS,
                'runs': RUNS,
                'seed': SEED,
                'bulk_size': BULK_SIZE,
                'bulk_minutes': BULK_SECONDS // 60,
                'excluded': facts.excluded,
                'estimated_open': estimated,
                'inactive_projects_left_out': not project_id,
            },
        }
    )
    return result


def stat(key: str, value: object, detail: str = '', **extra: object) -> dict:
    return {'key': key, 'value': value, 'detail': detail, **extra}


def daily_counts(done: list[Ticket], clock: Clock) -> dict[int, list[Ticket]]:
    days: dict[int, list[Ticket]] = {}
    for ticket in done:
        days.setdefault(clock.day(ticket.completed_at), []).append(ticket)
    return days


def streaks(days: set[int], today: int) -> tuple[int, int]:
    longest = run = 0
    previous = None
    for day in sorted(days):
        run = run + 1 if previous == day - 1 else 1
        longest = max(longest, run)
        previous = day
    current = 0
    day = today if today in days else today - 1
    while day in days:
        current += 1
        day -= 1
    return longest, current


def round_milestone(count: int) -> int:
    step = next((step for below, step in MILESTONE_STEPS if count < below), MILESTONE_STEP_MAX)
    return (count // step + 1) * step


def fun_stats(facts: Facts, clock: Clock, speed: dict) -> list[dict]:
    done = [t for t in facts.tickets if t.status == 'done' and t.completed_at is not None]
    if not done:
        return [item for item in (oldest_open(facts, clock),) if item]
    by_day = daily_counts(done, clock)
    stats = [best_day(by_day), streak_stat(by_day, clock), peak_hour(done, clock)]
    stats += cycle_extremes(done)
    stats += [
        oldest_open(facts, clock),
        busiest_agent(done, clock),
        hot_project(done, clock),
        night_points(done, clock),
        next_milestone(facts, clock, speed),
        most_blocked(facts),
    ]
    return [item for item in stats if item]


def best_day(by_day: dict[int, list[Ticket]]) -> dict:
    day, tickets = max(by_day.items(), key=lambda item: (len(item[1]), sum(t.size for t in item[1]), item[0]))
    return stat('best_day', len(tickets), day_label(day), points=round(sum(t.size for t in tickets), 1))


def streak_stat(by_day: dict[int, list[Ticket]], clock: Clock) -> dict:
    longest, current = streaks(set(by_day), clock.today)
    return stat('streak', longest, '', current=current)


def peak_hour(done: list[Ticket], clock: Clock) -> dict:
    hours = [0] * 24
    for ticket in done:
        hours[clock.hour(ticket.completed_at)] += 1
    hour = max(range(24), key=lambda h: (hours[h], -h))
    return stat('peak_hour', hour, '', tickets=hours[hour], share=round(hours[hour] / len(done), 2))


def cycle_extremes(done: list[Ticket]) -> list[dict]:
    timed = [(t.completed_at - t.claimed_at, t) for t in done if t.counted and t.claimed_at is not None]
    timed = [(seconds, t) for seconds, t in timed if seconds >= FAST_FLOOR_SECONDS]
    if not timed:
        return []
    fastest = min(timed, key=lambda item: (item[0], item[1].id))
    slowest = max(timed, key=lambda item: (item[0], item[1].id))
    return [
        stat('fastest', round(fastest[0]), fastest[1].title, task_id=fastest[1].id),
        stat('slowest', round(slowest[0]), slowest[1].title, task_id=slowest[1].id),
    ]


def oldest_open(facts: Facts, clock: Clock) -> dict | None:
    still_open = [t for t in facts.tickets if t.active and t.status in OPEN_STATES]
    if not still_open:
        return None
    ticket = min(still_open, key=lambda t: (t.created_at, t.id))
    return stat('oldest_open', clock.today - clock.day(ticket.created_at), ticket.title, task_id=ticket.id)


def busiest_agent(done: list[Ticket], clock: Clock) -> dict | None:
    counts: dict[str, int] = {}
    for ticket in done:
        if ticket.claimed_by and clock.today - clock.day(ticket.completed_at) < WEEK_DAYS:
            counts[ticket.claimed_by] = counts.get(ticket.claimed_by, 0) + 1
    if not counts:
        return None
    agent = max(sorted(counts), key=lambda key: counts[key])
    return stat('busiest_agent', counts[agent], agent)


def hot_project(done: list[Ticket], clock: Clock) -> dict | None:
    days: dict[str, set[int]] = {}
    for ticket in done:
        days.setdefault(ticket.project_id, set()).add(clock.day(ticket.completed_at))
    runs = {key: streaks(value, clock.today)[1] for key, value in days.items()}
    best = max(sorted(runs), key=lambda key: runs[key], default=None)
    if best is None or runs[best] < REPEAT_MIN:
        return None
    return stat('hot_project', runs[best], best, project_id=best)


def night_points(done: list[Ticket], clock: Clock) -> dict:
    recent = [t for t in done if clock.today - clock.day(t.completed_at) < MONTH_DAYS]
    night = [t for t in recent if clock.hour(t.completed_at) in NIGHT_HOURS]
    return stat('night_points', round(sum(t.size for t in night), 1), '', tickets=len(night))


def next_milestone(facts: Facts, clock: Clock, speed: dict) -> dict:
    count = sum(1 for t in facts.tickets if t.status == 'done')
    target = round_milestone(count)
    rate = speed['tickets_per_day']
    date = day_label(clock.today + max(1, math.ceil((target - count) / rate)) - 1) if rate > 0 else None
    return stat('next_milestone', target, date or '', remaining=target - count)


def most_blocked(facts: Facts) -> dict | None:
    if not facts.blocked_counts:
        return None
    titles = {t.id: t.title for t in facts.tickets}
    key = max(sorted(facts.blocked_counts), key=lambda k: facts.blocked_counts[k])
    if facts.blocked_counts[key] < REPEAT_MIN:
        return None
    return stat('most_blocked', facts.blocked_counts[key], titles[key], task_id=key)


def compare(db: sqlite3.Connection, project_id: str | None, now: float, offset_minutes: int,
            days: int = REPLAY_DAYS) -> list[dict]:
    clock = Clock(now, offset_minutes * 60)
    facts = load(db, project_id, clock)
    rows = []
    for method in METHODS:
        row = {'key': method.key, 'label': method.label}
        unfiltered = replace(method, keep_outliers=True)
        for name, priorities, variant in (('urgent', URGENT, method), ('wanted', WANTED, method),
                                          ('wanted_unfiltered', WANTED, unfiltered)):
            records = replay(facts, clock, variant, priorities, days)
            scored = [r for r in records if r['error'] is not None]
            row[name] = {
                'typical_error': typical_error(records),
                'mean_error': round(statistics.fmean(r['error'] for r in scored), 1) if scored else None,
                'scored': len(scored),
                'late': sum(r['late'] for r in scored),
                'records': records,
            }
        rows.append(row)
    return rows
