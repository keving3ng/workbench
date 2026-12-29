import sqlite3
import time

DAY_SECONDS = 86400
FIX_WINDOW_SECONDS = DAY_SECONDS
CLAIM_STARTS = ('claim', 'claim_resumed')
TARGET_PCT = 80
HUMAN_EDITS = ('updated', 'completed_retroactively')
RULE = (
    'An agent task completes cleanly when it reaches done with no retry and no manual fix. Retry: the task was '
    'claimed more than once (a new claim after a release, an expired ticket returned to the queue, a takeover or '
    'changes requested, or a claim back from blocked). An agent renewing its own lapsed lease on a ticket still in '
    'progress is not a retry. '
    'Manual fix: a human edit to the task or its result (any field, '
    'status included) from the moment it reached done until 24 hours later. Comments and review approvals are not '
    'edits. Rate = clean / agent tasks that reached done that UTC day; an agent task is one an agent claimed at least '
    'once. A day stays provisional until 24 hours after it ends.'
)

DONE_TASKS = f'''
SELECT t.id, t.completed_at,
  (SELECT count(*) FROM events e WHERE e.task_id=t.id AND (e.kind='claim' OR (e.kind='claim_resumed'
     AND CASE WHEN json_valid(e.body) THEN json_extract(e.body,'$.from') END='blocked'))) AS claims,
  EXISTS(SELECT 1 FROM events e WHERE e.task_id=t.id AND e.kind IN {CLAIM_STARTS} AND e.actor!=:human) AS agent,
  EXISTS(SELECT 1 FROM events e WHERE e.task_id=t.id AND e.actor=:human AND e.kind IN {HUMAN_EDITS}
         AND e.created_at>=t.completed_at AND e.created_at<=t.completed_at+:window) AS fixed
FROM tasks t WHERE t.status='done' AND t.completed_at>=:start AND t.completed_at<:end
'''


def day_label(start: float) -> str:
    return time.strftime('%Y-%m-%d', time.gmtime(start))


def completion_report(db: sqlite3.Connection, now: float, days: int, human: str) -> dict:
    today = now - now % DAY_SECONDS
    starts = [today - DAY_SECONDS * back for back in range(days - 1, -1, -1)]
    rows = {start: {'day': day_label(start), 'done': 0, 'clean': 0, 'retried': 0, 'manually_fixed': 0,
                    'not_agent': 0, 'provisional': start + DAY_SECONDS + FIX_WINDOW_SECONDS > now} for start in starts}
    params = {'human': human, 'window': FIX_WINDOW_SECONDS, 'start': starts[0], 'end': today + DAY_SECONDS}
    for task in db.execute(DONE_TASKS, params):
        row = rows[task['completed_at'] - task['completed_at'] % DAY_SECONDS]
        if not task['agent']:
            row['not_agent'] += 1
            continue
        retried, fixed = task['claims'] > 1, bool(task['fixed'])
        row['done'] += 1
        row['retried'] += retried
        row['manually_fixed'] += fixed
        row['clean'] += not (retried or fixed)
    daily = list(rows.values())
    for row in daily:
        row['rate_pct'] = round(100 * row['clean'] / row['done'], 1) if row['done'] else None
    done, clean = sum(row['done'] for row in daily), sum(row['clean'] for row in daily)
    return {'days': days, 'rule': RULE, 'done': done, 'clean': clean,
            'rate_pct': round(100 * clean / done, 1) if done else None, 'daily': daily}
