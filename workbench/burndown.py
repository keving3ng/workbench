"""Burndown projections, progress totals and fun stats for the homepage dashboard (BENCH-153).

Sizing: a ticket's ``complexity`` (1-10 points). Without one, the median of finished tickets in the same project,
then the median of all finished tickets, then 1 point.

Speed rule: a finished ticket counts toward speed only when it was finished by real work. Cancelled tickets never
count. Tickets closed with a retroactive reason, closed by the bulk review re-evaluation, closed in a burst of
BULK_SIZE or more unclaimed closes within BULK_SECONDS of each other, and umbrella tickets with subtickets are left
out of speed and arrivals. They still appear in the "done so far" totals.

Projection: each simulated day replays one real past local day (points finished and points that arrived), drawn
with weights that halve every HALF_LIFE_DAYS days of age. Idle days are drawn like any other day. The 50% and 85%
results of RUNS runs give the range. The seed is fixed, so one input always gives the same answer.

Usage: Workbench holds no token, cost or usage-limit data (dispatch events record only machine, coordinator, model
and phase), so usage limits are not modelled; days lost to them are already idle days in the history.
"""
import functools
import math
import random
import sqlite3
import statistics
import time
from bisect import bisect_left
from dataclasses import dataclass, field
from itertools import accumulate, islice

from workbench.dashboard import CLAIM_KINDS, DAY, blocked_owner, day_index, day_label

HISTORY_DAYS = 42
HALF_LIFE_DAYS = 14
RUNS = 500
SEED = 153
CAP_DAYS = 365
CHUNK_DAYS = 32
BULK_SIZE = 5
BULK_SECONDS = 600
DEFAULT_POINTS = 1.0
OPEN_STATES = ('needs_spec', 'ready', 'in_progress', 'blocked', 'review')
NIGHT_HOURS = range(0, 7)
FAST_FLOOR_SECONDS = 60
WEEK_DAYS = 7
MONTH_DAYS = 30
PERIODS = (('today', 1), ('week', WEEK_DAYS), ('month', MONTH_DAYS))
MILESTONE_STEPS = ((100, 10), (500, 50), (5000, 100))
MILESTONE_STEP_MAX = 1000
REPEAT_MIN = 2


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


@dataclass
class Facts:
    """Every ticket in scope plus the event facts the projection and fun stats need."""

    tickets: list[Ticket]
    blocked_counts: dict[str, int] = field(default_factory=dict)
    excluded: dict[str, int] = field(default_factory=dict)


def median_or_none(values: list[int]) -> float | None:
    return float(statistics.median(values)) if values else None


def size_tickets(tickets: list[Ticket]) -> None:
    """Complexity where known, else the project's finished median, else the overall finished median, else 1."""
    finished = [t for t in tickets if t.status == 'done' and t.complexity is not None]
    overall = median_or_none([t.complexity for t in finished]) or DEFAULT_POINTS
    by_project: dict[str, list[int]] = {}
    for ticket in finished:
        by_project.setdefault(ticket.project_id, []).append(ticket.complexity)
    medians = {key: median_or_none(values) for key, values in by_project.items()}
    for ticket in tickets:
        if ticket.complexity is not None:
            ticket.size = float(ticket.complexity)
            continue
        ticket.size = medians.get(ticket.project_id) or overall
        ticket.estimated = True


def bulk_closed(tickets: list[Ticket]) -> set[str]:
    """Unclaimed closes that land in a burst of BULK_SIZE or more, each within BULK_SECONDS of the previous one."""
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
    """The last claim before each completion: the cycle time start and the agent who finished it."""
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


def load(db: sqlite3.Connection, project_id: str | None) -> Facts:
    clause, params = ('AND t.project_id=?', (project_id,)) if project_id else ('', ())
    rows = db.execute(
        f"""SELECT t.id, t.project_id, t.title, t.status, t.complexity, t.created_at, t.completed_at, t.blocker,
            coalesce(p.status, 'active') = 'active' OR t.project_id = ? AS active
            FROM tasks t LEFT JOIN projects p ON p.id = t.project_id WHERE 1=1 {clause}""",
        (project_id, *params),
    ).fetchall()
    tickets = {row[0]: Ticket(*row[:8], active=bool(row[8])) for row in rows}
    attach_claims(db, tickets)
    retroactive = task_ids_with(db, "SELECT task_id FROM events WHERE kind='completed_retroactively'")
    reevaluated = task_ids_with(
        db, "SELECT task_id FROM events WHERE kind='auto_done' AND json_extract(body,'$.via')='reevaluation'"
    )
    parents = task_ids_with(db, 'SELECT DISTINCT parent_id FROM tasks WHERE parent_id IS NOT NULL')
    values = list(tickets.values())
    bulk = bulk_closed(values)
    excluded = {'cancelled': 0, 'retroactive': 0, 'bulk': 0, 'umbrella': 0}
    for ticket in values:
        reason = exclusion(ticket, retroactive, reevaluated | bulk, parents)
        if reason:
            ticket.counted = False
            excluded[reason] += 1
    size_tickets(values)
    blocked = dict(
        db.execute(
            """SELECT task_id, count(*) FROM events WHERE kind='updated' AND json_extract(body,'$.status')='blocked'
            GROUP BY task_id"""
        ).fetchall()
    )
    return Facts(values, {key: count for key, count in blocked.items() if key in tickets}, excluded)


def exclusion(ticket: Ticket, retroactive: set[str], bulk: set[str], parents: set[str]) -> str | None:
    """Why a ticket is left out of speed and arrivals, or None when it counts."""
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
    """Local calendar days for one UTC offset."""

    now: float
    offset: int

    @property
    def today(self) -> int:
        return day_index(self.now, self.offset)

    def day(self, timestamp: float) -> int:
        return day_index(timestamp, self.offset)

    def hour(self, timestamp: float) -> int:
        return int((timestamp + self.offset) % DAY // 3600)


def history(facts: Facts, clock: Clock) -> list[tuple[float, float, float]]:
    """(points finished, points arrived, tickets finished) for each complete local day before today, oldest first.

    The history starts at the first day a ticket existed, so a young instance is not diluted by empty days.
    """
    counted = [t for t in facts.tickets if t.counted]
    if not counted:
        return []
    first = max(clock.today - HISTORY_DAYS, min(clock.day(t.created_at) for t in counted))
    days = range(first, clock.today)
    done = dict.fromkeys(days, 0.0)
    arrived = dict.fromkeys(days, 0.0)
    finished = dict.fromkeys(days, 0.0)
    for ticket in counted:
        if ticket.status == 'done' and ticket.completed_at is not None and clock.day(ticket.completed_at) in done:
            done[clock.day(ticket.completed_at)] += ticket.size
            finished[clock.day(ticket.completed_at)] += 1
        if ticket.active and clock.day(ticket.created_at) in arrived:
            arrived[clock.day(ticket.created_at)] += ticket.size
    return [(done[day], arrived[day], finished[day]) for day in days]


def weights(count: int) -> list[float]:
    """Oldest first; the newest day weighs 1 and weight halves every HALF_LIFE_DAYS days."""
    return [0.5 ** ((count - 1 - i) / HALF_LIFE_DAYS) for i in range(count)]


def weighted_mean(values: list[float], weight: list[float]) -> float:
    total = sum(weight)
    return sum(v * w for v, w in zip(values, weight, strict=True)) / total if total else 0.0


def nearest_rank(sorted_days: list[float], fraction: float) -> int | None:
    """Nearest-rank percentile of ascending day counts; None when it lies beyond CAP_DAYS."""
    value = sorted_days[max(1, math.ceil(len(sorted_days) * fraction)) - 1]
    return None if value == math.inf else int(value)


def first_reach(peaks: list[float], target: float) -> float:
    """Days until a non-decreasing cumulative path reaches target (day 1 is the first day); inf when it never does."""
    if target <= 0:
        return 0
    index = bisect_left(peaks, target)
    return math.inf if index >= len(peaks) else index + 1


def sample_path(rng: random.Random, days: list[tuple[float, float]], cum_weights: list[float], goal: float,
                arrivals: bool) -> tuple[list[float], list[float]]:
    """One simulated future: running points finished, and the running peak of finished minus arrived."""
    done_path: list[float] = [0.0]
    net_path: list[float] = [0.0]
    peaks: list[float] = [0.0]
    while len(done_path) <= CAP_DAYS and (done_path[-1] < goal or (arrivals and peaks[-1] < goal)):
        picks = rng.choices(days, cum_weights=cum_weights, k=CHUNK_DAYS)
        done_path += islice(accumulate([p[0] for p in picks], initial=done_path[-1]), 1, None)
        if arrivals:
            net = list(islice(accumulate([p[0] - p[1] for p in picks], initial=net_path[-1]), 1, None))
            net_path += net
            peaks += islice(accumulate(net, max, initial=peaks[-1]), 1, None)
    return done_path[1:CAP_DAYS + 1], peaks[1:CAP_DAYS + 1]


def simulate(days: list[tuple[float, float]], targets: dict[str, float], arrivals: bool = True,
             runs: int = RUNS, seed: int = SEED) -> dict:
    """Monte Carlo days to finish each target; see simulate_inputs. Inputs only change when tickets are created,
    finished or move queue, so the answer is memoized and comments, claims and other events reuse it."""
    return simulate_inputs(tuple(days), tuple(targets.items()), arrivals, runs, seed)


@functools.lru_cache(maxsize=32)
def simulate_inputs(days: tuple[tuple[float, float], ...], target_items: tuple[tuple[str, float], ...], arrivals: bool,
                    runs: int, seed: int) -> dict:
    """Monte Carlo days to finish each target, without and with arrivals, from (finished, arrived) past days.

    Each simulated day replays one past day drawn by recency weight. Returns
    {target: {'alone': [p50, p85], 'arrivals': [p50, p85]}}; a None day means beyond CAP_DAYS.
    """
    targets = dict(target_items)
    rng = random.Random(seed)
    cum_weights = list(accumulate(weights(len(days))))
    goal = max(targets.values(), default=0)
    smallest = min(targets.values(), default=0)
    results: dict[str, dict[str, list[float]]] = {key: {'alone': [], 'arrivals': []} for key in targets}
    stuck = 0
    for _ in range(runs):
        # Once over half the runs never reach even the smallest target, every arrivals median is already beyond
        # the horizon, so later runs skip that path: the answer is the same and a near-growing queue stays fast.
        with_arrivals = arrivals and stuck * 2 <= runs
        done_path, net_peaks = sample_path(rng, days, cum_weights, goal, with_arrivals)
        stuck += with_arrivals and first_reach(net_peaks, smallest) == math.inf
        for key, target in targets.items():
            results[key]['alone'].append(first_reach(done_path, target))
            results[key]['arrivals'].append(first_reach(net_peaks, target) if with_arrivals else math.inf)
    summary: dict[str, dict[str, list[int | None]]] = {}
    for key, scenarios in results.items():
        summary[key] = {}
        for name, values in scenarios.items():
            values.sort()
            summary[key][name] = [nearest_rank(values, 0.5), nearest_rank(values, 0.85)]
    return summary


@dataclass
class Queue:
    tickets: int = 0
    points: float = 0.0
    estimated: int = 0

    def add(self, ticket: Ticket) -> None:
        self.tickets += 1
        self.points += ticket.size
        self.estimated += ticket.estimated


def queues(facts: Facts) -> dict[str, Queue]:
    """Open work in active projects: the ready queue and the blocked queue split by who it waits on."""
    found = {key: Queue() for key in ('ready', 'blocked', 'blocked_user', 'blocked_other', 'all')}
    for ticket in facts.tickets:
        if not ticket.active or ticket.status not in ('ready', 'blocked') or not ticket.counted:
            continue
        found[ticket.status].add(ticket)
        found['all'].add(ticket)
        if ticket.status == 'blocked':
            found['blocked_user' if blocked_owner(ticket.blocker) == 'user' else 'blocked_other'].add(ticket)
    return found


def finish(clock: Clock, days: list[int | None]) -> dict:
    """A [p50, p85] day range with the local finish dates (day 1 is today)."""
    dates = [None if d is None else day_label(clock.today + max(d, 1) - 1) for d in days]
    return {'days': list(days), 'dates': dates}


def projection(clock: Clock, found: dict[str, Queue], past: list[tuple[float, float, float]]) -> dict:
    """Each queue's state ('ok', 'empty' or 'no_history') with its ranges; arrivals may also be 'growing'."""
    weight = weights(len(past))
    speed = weighted_mean([d[0] for d in past], weight) if past else 0.0
    arrivals = weighted_mean([d[1] for d in past], weight) if past else 0.0
    targets = {key: queue.points for key, queue in found.items() if queue.tickets}
    ranges = simulate([d[:2] for d in past], targets, arrivals < speed) if targets and speed > 0 else {}
    out = {}
    for key, queue in found.items():
        item = {'tickets': queue.tickets, 'points': round(queue.points, 1), 'estimated': queue.estimated}
        if not queue.tickets:
            item['state'] = 'empty'
        elif speed <= 0:
            item['state'] = 'no_history'
        else:
            item['state'] = 'ok'
            item['alone'] = finish(clock, ranges[key]['alone'])
            item['arrivals'] = (
                {'state': 'growing'} if arrivals >= speed else {'state': 'ok', **finish(clock, ranges[key]['arrivals'])}
            )
        out[key] = item
    return {
        'queues': out,
        'speed': {
            'points_per_day': round(speed, 2),
            'arrivals_per_day': round(arrivals, 2),
            'tickets_per_day': round(weighted_mean([d[2] for d in past], weight), 2) if past else 0.0,
            'history_days': len(past),
            'active_days': sum(1 for d in past if d[0]),
        },
    }


def done_totals(facts: Facts, clock: Clock) -> list[dict]:
    """Tickets and points finished today, in 7 and 30 local days, and all time, each with the period before."""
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


def build(db: sqlite3.Connection, project_id: str | None, now: float, offset_minutes: int) -> dict:
    clock = Clock(now, offset_minutes * 60)
    facts = load(db, project_id)
    past = history(facts, clock)
    found = queues(facts)
    result = projection(clock, found, past)
    estimated = sum(1 for t in facts.tickets if t.active and t.status in OPEN_STATES and t.estimated)
    result.update(
        {
            'done': done_totals(facts, clock),
            'fun': fun_stats(facts, clock, result['speed']),
            'method': {
                'history_days': HISTORY_DAYS,
                'half_life_days': HALF_LIFE_DAYS,
                'runs': RUNS,
                'seed': SEED,
                'bulk_size': BULK_SIZE,
                'bulk_minutes': BULK_SECONDS // 60,
                'excluded': facts.excluded,
                'estimated_open': estimated,
                'inactive_projects_left_out': not project_id,
                'usage': 'none',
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
    """Longest run of consecutive days, and the run ending today (or yesterday, when today has none yet)."""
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
    """Fastest and slowest claimed ticket, claim to done; sub-minute closes are bookkeeping, not work."""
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
    """The project with the longest current run of days with a finished ticket (at least two days)."""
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


def generated(now: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now))


def backtest(db: sqlite3.Connection, project_id: str | None, as_of: float, offset_minutes: int) -> dict:
    """Project as of an earlier moment from what was known then, and compare with what really happened.

    The queue is every ticket that existed then and was still open (statuses at that moment are not stored, so
    blocked and needs-spec work counts too), sized with today's estimates. ``actual_days`` is the number of days
    until counted completions after ``as_of`` added up to the queue's points.
    """
    clock = Clock(as_of, offset_minutes * 60)
    facts = load(db, project_id)
    known = [t for t in facts.tickets if t.created_at < as_of]
    for ticket in known:
        if ticket.completed_at is not None and ticket.completed_at >= as_of:
            ticket.status = 'ready'
    past = history(Facts(known), clock)
    queue = Queue()
    for ticket in known:
        if ticket.counted and ticket.active and ticket.status in OPEN_STATES:
            queue.add(ticket)
    projected = projection(clock, {'all': queue}, past)
    later = sorted(
        (t.completed_at, t.size) for t in facts.tickets if t.counted and t.completed_at and t.completed_at >= as_of
    )
    actual = None
    running = 0.0
    for completed_at, size in later:
        running += size
        if running >= queue.points:
            actual = clock.day(completed_at) - clock.today + 1
            break
    queued = [t for t in known if t.counted and t.active and t.status in OPEN_STATES]
    cleared = None
    if queued and all(t.completed_at is not None for t in queued):
        cleared = clock.day(max(t.completed_at for t in queued)) - clock.today + 1
    return {
        'as_of': generated(as_of),
        **projected['queues']['all'],
        'speed': projected['speed'],
        'actual_days': actual,
        'cleared_days': cleared,
    }
