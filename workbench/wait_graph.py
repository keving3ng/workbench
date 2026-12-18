"""BENCH-174: the wait graph across depends_on, blocked_by and blocker.resolution.task_id links.

A blocked ticket waits on the ticket its blocker resolution names, as well as on its depends_on tickets, so
a cycle through any mix of those links means none of the tickets on it can ever finish. Writes that would
close such a cycle are refused with the cycle named, and a read-only report lists blocked tickets whose
chain is circular or leads to a ticket that will never be done.
"""
import json
import sqlite3
from collections import deque

from workbench.errors import Problem
from workbench.statuses import TERMINAL


def _resolution_target(blocker: str | None) -> str:
    try:
        data = json.loads(blocker) if blocker else None
    except ValueError:
        return ''
    resolution = data.get('resolution') if isinstance(data, dict) else None
    named = resolution.get('task_id') if isinstance(resolution, dict) else None
    return named.strip().upper() if isinstance(named, str) else ''


def edges(db: sqlite3.Connection, unfinished_only: bool = False) -> dict[str, set[str]]:
    """Ticket -> the tickets it waits on. A resolution link counts while its ticket is blocked.

    With unfinished_only, links into done or cancelled tickets are dropped: those waits are already over.
    """
    status = {row[0]: row[1] for row in db.execute('SELECT id,status FROM tasks')}
    graph: dict[str, set[str]] = {key: set() for key in status}
    for task_id, depends_on in db.execute('SELECT task_id,depends_on FROM dependencies'):
        graph.setdefault(task_id, set()).add(depends_on)
    for key, blocker in db.execute("SELECT id,blocker FROM tasks WHERE status='blocked' AND blocker IS NOT NULL"):
        named = _resolution_target(blocker)
        if named in status:
            graph[key].add(named)
    if unfinished_only:
        graph = {
            key: {t for t in targets if status.get(t) not in TERMINAL}
            for key, targets in graph.items() if status.get(key) not in TERMINAL
        }
    return graph


def _trace(previous: dict[str, str | None], node: str) -> list[str]:
    """The BFS path from the start to node, read back through previous."""
    path = [node]
    while previous[path[-1]] is not None:
        path.append(previous[path[-1]])
    return path[::-1]


def _path(graph: dict[str, set[str]], start: str, goal: str) -> list[str] | None:
    """The shortest path start -> ... -> goal, or None."""
    previous: dict[str, str | None] = {start: None}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        targets = graph.get(node, set())
        if goal in targets:
            return [*_trace(previous, node), goal]
        for target in sorted(targets - previous.keys()):
            previous[target] = node
            queue.append(target)
    return None


def cycle_through(graph: dict[str, set[str]], key: str) -> list[str] | None:
    """The shortest wait cycle that starts and ends at key, or None."""
    return _path(graph, key, key)


def refuse_cycle(db: sqlite3.Connection, keys: list[str], prefix: str = '') -> None:
    """Raise 409 naming the cycle when any of keys now sits on a wait cycle (call inside the write)."""
    graph = edges(db)
    for key in keys:
        cycle = cycle_through(graph, key)
        if cycle:
            raise Problem(
                409,
                f"{prefix}this would create a dependency cycle: {' -> '.join(cycle)} "
                '(depends_on, blocked_by and blocker.resolution.task_id links all count)',
                'dependency_cycle',
                {'cycle': cycle},
            )


def _visit(graph: dict[str, set[str]], root: str, seen: set[str], order: list[str]) -> None:
    """Iterative depth-first walk from root, appending each node once all it reaches is finished."""
    seen.add(root)
    work = [(root, iter(sorted(graph.get(root, ()))))]
    while work:
        node, targets = work[-1]
        target = next((t for t in targets if t not in seen), None)
        if target is None:
            work.pop()
            order.append(node)
            continue
        seen.add(target)
        work.append((target, iter(sorted(graph.get(target, ())))))


def _reach(graph: dict[str, set[str]], start: str, skip: set[str]) -> set[str]:
    found = {start}
    queue = deque([start])
    while queue:
        for target in graph.get(queue.popleft(), set()) - found - skip:
            found.add(target)
            queue.append(target)
    return found


def _cyclic_nodes(graph: dict[str, set[str]]) -> set[str]:
    """Nodes on some cycle (Kosaraju): strongly connected components of two or more, or with a self-loop."""
    order: list[str] = []
    seen: set[str] = set()
    for root in sorted(graph):
        if root not in seen:
            _visit(graph, root, seen, order)
    reverse: dict[str, set[str]] = {key: set() for key in graph}
    for key, targets in graph.items():
        for target in targets:
            reverse.setdefault(target, set()).add(key)
    assigned: set[str] = set()
    cyclic: set[str] = set()
    for node in reversed(order):
        if node in assigned:
            continue
        component = _reach(reverse, node, assigned)
        assigned |= component
        if len(component) > 1 or node in graph.get(node, ()):
            cyclic |= component
    return cyclic


def stuck(db: sqlite3.Connection, project: str | None) -> list[dict]:
    """Blocked tickets whose wait chain is circular or runs into a cancelled ticket named as the resolution."""
    graph = edges(db, unfinished_only=True)
    cyclic = _cyclic_nodes(graph)
    dead_ends = {}
    for key, blocker in db.execute("SELECT id,blocker FROM tasks WHERE status='blocked' AND blocker IS NOT NULL"):
        named = _resolution_target(blocker)
        row = db.execute('SELECT status FROM tasks WHERE id=?', (named,)).fetchone() if named else None
        if row and row[0] == 'cancelled':
            dead_ends[key] = named
    rows = db.execute(
        "SELECT id,project_id,title,priority FROM tasks WHERE status='blocked' AND (? IS NULL OR project_id=?) "
        'ORDER BY id',
        (project, project),
    ).fetchall()
    items = []
    for row in rows:
        item = _diagnose(graph, cyclic, dead_ends, row['id'])
        if item:
            items.append({'id': row['id'], 'project_id': row['project_id'], 'title': row['title'],
                          'priority': row['priority'], **item})
    return items


def _diagnose(graph: dict[str, set[str]], cyclic: set[str], dead_ends: dict[str, str], key: str) -> dict | None:
    """The nearest problem on key's chain: a cycle it is on or waits on, or a cancelled resolution ticket."""
    previous: dict[str, str | None] = {key: None}
    queue = deque([key])
    while queue:
        node = queue.popleft()
        if node in cyclic or node in dead_ends:
            chain = _trace(previous, node)
            if node in cyclic:
                loop = cycle_through(graph, node) or [node]
                return {'reason': 'circular', 'chain': chain, 'cycle': loop}
            return {'reason': 'cancelled_resolution', 'chain': [*chain, dead_ends[node]], 'cycle': []}
        for target in sorted(graph.get(node, ())):
            if target not in previous:
                previous[target] = node
                queue.append(target)
    return None
