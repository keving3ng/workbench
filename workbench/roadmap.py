import sqlite3
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from workbench import burndown

OPEN_MILESTONES = ('active', 'planned')
PLANNING_LEAD_DAYS = 3
WEEK_DAYS = 7
NO_DATE = '9999-12-31'


@dataclass(frozen=True)
class Windows:
    today: str
    week_end: str
    month_end: str

    def group_of(self, target: str | None) -> str:
        if target is None or target > self.month_end:
            return 'later'
        return 'week' if target <= self.week_end else 'month'


def windows(today: date) -> Windows:
    earliest_end = today + timedelta(days=PLANNING_LEAD_DAYS)
    week_end = earliest_end + timedelta(days=(WEEK_DAYS - earliest_end.isoweekday()) % WEEK_DAYS)
    last_day = monthrange(week_end.year, week_end.month)[1]
    return Windows(today.isoformat(), week_end.isoformat(), week_end.replace(day=last_day).isoformat())


def roadmap_order(milestone: dict) -> tuple:
    return (milestone['target_date'] or NO_DATE, OPEN_MILESTONES.index(milestone['status']),
            milestone['created_at'], milestone['id'])


def forecast_state(milestone: dict, open_tickets: list[burndown.Ticket], speed: burndown.Pace) -> str:
    if not open_tickets:
        return 'nothing_left' if milestone['progress']['total_tickets'] else 'no_tickets'
    if milestone['dispatch_hold_active'] or not any(ticket.active for ticket in open_tickets):
        return 'paused'
    if speed.done <= 0:
        return 'no_history'
    return 'ok' if all(ticket.active for ticket in open_tickets) else 'partly_paused'


def misses(target: str | None, finish: str | None, clock: burndown.Clock) -> bool:
    earliest_finish = finish or burndown.day_label(clock.today + burndown.CAP_DAYS)
    return target is not None and earliest_finish > target


def forecasts(planned: list[tuple[dict, list[str]]], facts: burndown.Facts, clock: burndown.Clock,
              speed: burndown.Pace) -> dict[str, dict]:
    tickets = {ticket.id: ticket for ticket in facts.tickets}
    found: dict[str, dict] = {}
    targets: dict[str, float] = {}
    work_so_far = 0.0
    for milestone, member_ids in planned:
        open_tickets = [tickets[key] for key in member_ids if tickets[key].status in burndown.OPEN_STATES]
        state = forecast_state(milestone, open_tickets, speed)
        found[milestone['id']] = {'state': state, 'date': None, 'late': False}
        if state not in ('ok', 'partly_paused'):
            continue
        work_so_far += sum(ticket.size for ticket in open_tickets if ticket.active and ticket.counted)
        if state == 'ok':
            targets[milestone['id']] = work_so_far
    if not targets:
        return found
    due = {milestone['id']: milestone['target_date'] for milestone, _ in planned}
    for key, result in burndown.simulate(speed.days, targets, arrivals=False).items():
        finish = burndown.date_of(clock, result['alone'][0])
        found[key].update(date=finish, late=misses(due[key], finish, clock))
    return found


def summary_row(milestone: dict, forecast: dict, today: str) -> dict:
    target = milestone['target_date']
    return {
        'id': milestone['id'],
        'title': milestone['title'],
        'outcome': milestone['outcome'],
        'status': milestone['status'],
        'target_date': target,
        'overdue': target is not None and target < today,
        'open_tickets': milestone['progress']['remaining'],
        'blocked_tickets': milestone['progress']['by_status']['blocked'],
        'forecast': forecast,
    }


def build(db: sqlite3.Connection, milestones: list[tuple[dict, list[str]]], now: float, offset_minutes: int) -> dict:
    clock = burndown.Clock(now, offset_minutes * 60)
    window = windows(date.fromisoformat(burndown.day_label(clock.today)))
    planned = sorted((item for item in milestones if item[0]['status'] in OPEN_MILESTONES),
                     key=lambda item: roadmap_order(item[0]))
    facts = burndown.load(db, None, clock)
    in_milestones = {key for _, member_ids in milestones for key in member_ids}
    speed = burndown.recent_pace(facts, clock, in_milestones)
    forecast = forecasts(planned, facts, clock, speed)
    groups: dict[str, list[dict]] = {'week': [], 'month': [], 'later': []}
    for milestone, _ in planned:
        row = summary_row(milestone, forecast[milestone['id']], window.today)
        groups[window.group_of(milestone['target_date'])].append(row)
    return {'today': window.today, 'week_end': window.week_end, 'month_end': window.month_end, 'groups': groups}
