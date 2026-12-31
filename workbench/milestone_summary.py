import json
import sqlite3
import time
from collections import deque
from dataclasses import dataclass, field

from workbench import preflight
from workbench.dispatch_hold import EXPEDITED_PRIORITY, is_holding
from workbench.release_waits import release_wait_ids
from workbench.review_reasons import REVIEW_REASONS, USER_OWNERS
from workbench.statuses import NEEDS_SPEC, STATES, TERMINAL

STATE_ORDER = ('running', 'executable', 'stale_evidence', 'omitted', 'unsupported', 'waiting_on_dependencies',
               'blocked', 'awaiting_release', 'awaiting_human', 'unknown')
DEFAULT_PRIORITY = 2
TASK_COLUMNS = ('id', 'parent_id', 'milestone_id', 'title', 'status', 'project_id', 'priority', 'claim_until',
                'blocker', 'review_reason', 'updated_at')
ACTION_ORDER = ('decide', 'act', 'break_cycle', 'resolve_external', 'start', 'clear_preflight', 'unblock',
                'lift_hold', 'spec', 'resume_project', 'start_by_hand', 'confirm', 'check')
ACTION_OWNER = {'decide': 'kevin', 'act': 'kevin', 'lift_hold': 'kevin', 'resume_project': 'kevin',
                'start_by_hand': 'kevin', 'confirm': 'bullpen'}
EVIDENCE_ACTION = {'stale_evidence': 'confirm', 'omitted': 'confirm', 'unsupported': 'start_by_hand'}
FULL_PERCENT = 100


@dataclass
class Snapshot:
    tasks: dict[str, dict]
    depends: dict[str, set[str]]
    children: dict[str, set[str]]
    project_status: dict[str, str]
    holding: set[str]
    now: float
    partial_schema: bool
    owners: dict[str, str | None] = field(default_factory=dict)
    waiters: dict[str, set[str]] | None = None
    release_waits: set[str] = field(default_factory=set)
    evidence: preflight.Evidence = field(default_factory=preflight.Evidence)

    def effective(self, key: str) -> str | None:
        if key not in self.owners:
            chain: list[str] = []
            seen: set[str] = set()
            current: str | None = key
            found = None
            while current in self.tasks and current not in seen:
                if current in self.owners:
                    found = self.owners[current]
                    break
                seen.add(current)
                chain.append(current)
                task = self.tasks[current]
                if task['milestone_id']:
                    found = task['milestone_id']
                    break
                current = task['parent_id']
            for item in chain:
                self.owners[item] = found
        return self.owners[key]


def load(db: sqlite3.Connection) -> Snapshot:
    present = {r[1] for r in db.execute('PRAGMA table_info(tasks)')}
    columns = [c for c in TASK_COLUMNS if c in present]
    tasks = {}
    for row in db.execute(f"SELECT {','.join(columns)} FROM tasks"):
        task = {c: None for c in TASK_COLUMNS} | dict(row)
        task['milestone_id'] = task['milestone_id'] or None
        tasks[task['id']] = task
    depends: dict[str, set[str]] = {}
    for task_id, target in db.execute('SELECT task_id,depends_on FROM dependencies'):
        depends.setdefault(task_id, set()).add(target)
    children: dict[str, set[str]] = {}
    for task in tasks.values():
        if task['parent_id']:
            children.setdefault(task['parent_id'], set()).add(task['id'])
    project_columns = {r[1] for r in db.execute('PRAGMA table_info(projects)')}
    project_status = {r[0]: r[1] for r in db.execute(
        'SELECT id,' + ('status' if 'status' in project_columns else "'active'") + ' FROM projects')}
    milestone_columns = {r[1] for r in db.execute('PRAGMA table_info(milestones)')}
    holding = {r['id'] for r in db.execute('SELECT * FROM milestones') if is_holding(dict(r))} \
        if 'dispatch_hold' in milestone_columns else set()
    now = time.time()
    return Snapshot(tasks, depends, children, project_status, holding, now, len(columns) < len(TASK_COLUMNS),
                    release_waits=release_wait_ids(db), evidence=preflight.load_evidence(db, now))


def blocker_of(task: dict) -> dict:
    try:
        value = json.loads(task['blocker']) if task['blocker'] else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def resolution_of(task: dict) -> dict:
    resolution = blocker_of(task).get('resolution')
    return resolution if isinstance(resolution, dict) else {}


def waits_on(snap: Snapshot, key: str) -> tuple[set[str], set[str]]:
    task = snap.tasks[key]
    targets = set(snap.depends.get(key, ()))
    named = resolution_of(task).get('task_id') if task['status'] == 'blocked' else None
    if isinstance(named, str) and named.strip():
        targets.add(named.strip().upper())
    missing = {t for t in targets if t not in snap.tasks}
    open_targets = {t for t in targets - missing if snap.tasks[t]['status'] not in TERMINAL}
    open_targets |= {c for c in snap.children.get(key, ()) if snap.tasks[c]['status'] not in TERMINAL}
    return open_targets, missing


def cyclic(graph: dict[str, set[str]]) -> set[str]:
    found: set[str] = set()
    for start in graph:
        seen = set()
        queue = deque(graph[start])
        while queue:
            node = queue.popleft()
            if node == start:
                found.add(start)
                break
            if node in seen:
                continue
            seen.add(node)
            queue.extend(graph.get(node, ()))
    return found


def flags_of(snap: Snapshot, task: dict, wait: tuple[set[str], set[str]], members: set[str],
             loops: set[str]) -> list[str]:
    waits, missing = wait
    status = task['status']
    owner = resolution_of(task).get('owner')
    claimed = bool(task['claim_until'] and task['claim_until'] > snap.now)
    shipping = task['id'] in snap.release_waits and not waits
    candidates = {
        'claimed': claimed,
        'stale_claim': status in ('in_progress', 'waiting_for_results') and not claimed,
        'waiting_for_results': status == 'waiting_for_results',
        'ready': status == 'ready',
        'decision': status == 'review' and task['review_reason'] in REVIEW_REASONS,
        'review_without_reason': status == 'review' and task['review_reason'] not in REVIEW_REASONS,
        'user_action': status == 'blocked' and owner in USER_OWNERS,
        'blocker': status == 'blocked' and owner not in USER_OWNERS and not waits and not shipping,
        'release_wait': shipping,
        'dependencies': bool(waits & members),
        'external_dependency': bool(waits - members),
        'missing_dependency': bool(missing),
        'cycle': task['id'] in loops,
        'dispatch_hold': snap.effective(task['id']) in snap.holding
        and (task['priority'] if task['priority'] is not None else DEFAULT_PRIORITY) > EXPEDITED_PRIORITY,
        'project_paused': snap.project_status.get(task['project_id'], 'active') != 'active',
        'needs_spec': status == NEEDS_SPEC,
        'unknown_status': status not in STATES,
    }
    return [name for name, on in candidates.items() if on]


def state_of(flags: list[str]) -> str:
    has = set(flags).__contains__
    if has('claimed'):
        return 'running'
    if has('unknown_status') or has('stale_claim'):
        return 'unknown'
    if has('decision') or has('review_without_reason') or has('user_action'):
        return 'awaiting_human'
    if has('cycle'):
        return 'blocked'
    if has('dependencies') or has('external_dependency'):
        return 'waiting_on_dependencies'
    if has('missing_dependency'):
        return 'unknown'
    if has('dispatch_hold') or has('project_paused') or has('needs_spec') or has('blocker'):
        return 'blocked'
    if has('release_wait'):
        return 'awaiting_release'
    return 'executable' if has('ready') else 'unknown'


def action_of(state: str, flags: list[str], check: dict | None = None) -> str | None:
    has = set(flags).__contains__
    if state in EVIDENCE_ACTION:
        return EVIDENCE_ACTION[state]
    if check and check['verdict'] == 'refused':
        return 'clear_preflight'
    if state == 'awaiting_human':
        return 'decide' if has('decision') else 'act' if has('user_action') else 'check'
    if state == 'unknown':
        return 'check'
    if state == 'executable':
        return 'start'
    if state != 'blocked':
        return None
    for flag, action in (('cycle', 'break_cycle'), ('project_paused', 'resume_project'),
                         ('dispatch_hold', 'lift_hold'), ('needs_spec', 'spec')):
        if has(flag):
            return action
    return 'unblock'


def downstream(reverse: dict[str, set[str]], start: str) -> set[str]:
    found: set[str] = set()
    queue = deque(reverse.get(start, ()))
    while queue:
        node = queue.popleft()
        if node in found or node == start:
            continue
        found.add(node)
        queue.extend(reverse.get(node, ()))
    return found


def waiters_of(snap: Snapshot) -> dict[str, set[str]]:
    if snap.waiters is None:
        index: dict[str, set[str]] = {}
        for key, task in snap.tasks.items():
            if task['status'] in TERMINAL:
                continue
            for target in waits_on(snap, key)[0]:
                index.setdefault(target, set()).add(key)
        snap.waiters = index
    return snap.waiters


def successors_from(snap: Snapshot, starts: list[str]) -> dict[str, list[str]]:
    index = waiters_of(snap)
    found: dict[str, list[str]] = {}
    queue = deque(starts)
    while queue:
        key = queue.popleft()
        if key in found:
            continue
        found[key] = sorted(index.get(key, ()))
        queue.extend(found[key])
    return {key: after for key, after in found.items() if after}


def outside_successors(snap: Snapshot, successors: dict[str, list[str]], members: set[str]) -> list[dict]:
    reached = {key for after in successors.values() for key in after} - members
    return [
        {'id': key, 'milestone_id': snap.effective(key), 'project_id': snap.tasks[key]['project_id'],
         'status': snap.tasks[key]['status']}
        for key in sorted(reached)
    ]


def percent_done(done: int, counted: int) -> int:
    if not counted:
        return 0
    percent = round(FULL_PERCENT * done / counted)
    return min(percent, FULL_PERCENT - 1) if done < counted else percent


def priority_of(task: dict) -> int:
    return task['priority'] if task['priority'] is not None else DEFAULT_PRIORITY


def checked_state(snap: Snapshot, key: str, state: str) -> tuple[str, dict | None]:
    if state != 'executable':
        return state, None
    check = preflight.verdict(snap.evidence, key, snap.depends.get(key, set()), snap.now)
    return preflight.VERDICT_STATE[check['verdict']], check


def owned_by_check(ranked: list[dict], checks: dict[str, dict]) -> None:
    for item in ranked:
        if item['action'] == 'clear_preflight':
            item['owner'] = checks[item['id']]['owner']


def summarize(snap: Snapshot, member_ids: list[str], show_paused: bool = False) -> dict:
    members = list(dict.fromkeys(member_ids))
    member_set = set(members)
    rows = [snap.tasks[key] for key in members]
    open_rows = [r for r in rows if r['status'] not in TERMINAL]
    graph: dict[str, set[str]] = {}
    missing_by: dict[str, set[str]] = {}
    for row in open_rows:
        graph[row['id']], missing_by[row['id']] = waits_on(snap, row['id'])
    external = {t for targets in graph.values() for t in targets} - member_set
    full = dict(graph)
    for key in external:
        full[key] = waits_on(snap, key)[0]
    loops = cyclic(full)
    reverse: dict[str, set[str]] = {}
    for key, targets in graph.items():
        for target in targets:
            reverse.setdefault(target, set()).add(key)
    states = dict.fromkeys(STATE_ORDER, 0)
    flag_counts: dict[str, int] = {}
    member_states = {}
    checks: dict[str, dict] = {}
    candidates = []
    for row in open_rows:
        flags = flags_of(snap, row, (graph[row['id']], missing_by[row['id']]), member_set, loops)
        state, check = checked_state(snap, row['id'], state_of(flags))
        if check:
            checks[row['id']] = check
        states[state] += 1
        for flag in flags:
            flag_counts[flag] = flag_counts.get(flag, 0) + 1
        member_states[row['id']] = {'state': state, 'flags': flags, **({'evidence': check} if check else {})}
        action = action_of(state, flags, check)
        if action:
            candidates.append((row, action))
    candidates += [(snap.tasks[key], 'resolve_external') for key in external]
    visible = [(row, action) for row, action in candidates
               if show_paused or snap.project_status.get(row['project_id'], 'active') == 'active']
    ranked = sorted(
        (rank(snap, reverse, row, action, member_set) for row, action in visible),
        key=lambda item: (item['urgency'], -item['impact'], ACTION_ORDER.index(item['action']), item['id']),
    )
    owned_by_check(ranked, checks)
    missing = sorted({t for found in missing_by.values() for t in found})
    successors = successors_from(snap, [*members, *sorted(external)])
    done = sum(r['status'] == 'done' for r in rows)
    cancelled = sum(r['status'] == 'cancelled' for r in rows)
    counted = len(rows) - cancelled
    deadlines = [r['claim_until'] for r in open_rows if r['claim_until'] and r['claim_until'] > snap.now]
    deadlines += [blocker_of(r).get('check_after') for r in open_rows if r['status'] == 'blocked']
    deadlines = [d for d in deadlines if isinstance(d, int | float) and d > snap.now]
    return {
        'members': len(rows),
        'done': done,
        'cancelled': cancelled,
        'counted': counted,
        'percent': percent_done(done, counted),
        'open': len(open_rows),
        'states': states,
        'flags': flag_counts,
        'overlapping': sum(len(item['flags']) > 1 for item in member_states.values()),
        'member_states': member_states,
        'decisions_for_kevin': flag_counts.get('decision', 0),
        'actions_for_kevin': flag_counts.get('user_action', 0),
        'external_blockers': [
            {'id': key, 'title': snap.tasks[key]['title'], 'status': snap.tasks[key]['status'],
             'project_id': snap.tasks[key]['project_id'], 'blocks': sorted(reverse.get(key, ()))}
            for key in sorted(external)
            if show_paused or snap.project_status.get(snap.tasks[key]['project_id'], 'active') == 'active'
        ],
        'successors': successors,
        'downstream_outside': outside_successors(snap, successors, member_set | external),
        'cycles': sorted(loops & member_set),
        'next_action': ranked[0] if ranked else None,
        'next_actions': ranked[:5],
        'hidden_actions': len(candidates) - len(visible),
        'freshness': {
            'as_of': snap.now,
            'latest_change_at': max((r['updated_at'] for r in rows if r['updated_at']), default=None),
            'changes_by': min(deadlines, default=None),
        },
        'partial': bool(missing) or snap.partial_schema,
        'missing': missing,
        'evidence': {'preflight': preflight.report(snap.evidence, checks, {k: snap.tasks[k]['title'] for k in checks})},
    }


def rank(snap: Snapshot, reverse: dict[str, set[str]], row: dict, action: str, members: set[str]) -> dict:
    unlocked = downstream(reverse, row['id']) & members
    pool = [row, *(snap.tasks[key] for key in unlocked)]
    return {
        'id': row['id'],
        'title': row['title'],
        'project_id': row['project_id'],
        'action': action,
        'owner': ACTION_OWNER.get(action, 'agent'),
        'member': row['id'] in members,
        'urgency': min(priority_of(task) for task in pool),
        'impact': len(unlocked),
        'unlocks': sorted(unlocked),
    }
