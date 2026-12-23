'use strict';
(function (root) {
  const CLOSED = ['done', 'cancelled'];

  function isOpen(task) {
    return !CLOSED.includes(task.status);
  }

  function byNumber(a, b) {
    return a.localeCompare(b, undefined, { numeric: true });
  }

  function graphOf(tasks, summary) {
    return {
      tasks,
      byId: new Map(tasks.map(task => [task.id, task])),
      outside: new Map((summary?.external_blockers || []).map(item => [item.id, item])),
      missing: summary?.missing || [],
      states: summary?.member_states || {}
    };
  }

  function missingResolution(graph, task) {
    if (task.status !== 'blocked') return [];
    const named = task.blocker?.resolution?.task_id;
    if (typeof named !== 'string') return [];
    const id = named.trim().toUpperCase();
    return graph.missing.includes(id) ? [id] : [];
  }

  function openPrerequisites(graph, task) {
    const children = graph.tasks.filter(child => child.parent_id === task.id && isOpen(child)).map(child => child.id);
    const unavailable = missingResolution(graph, task);
    return [...new Set([...(task.blocked_by || []), ...children, ...unavailable])].sort(byNumber);
  }

  function stateOf(graph, task) {
    if (!isOpen(task)) return task.status;
    return graph.states[task.id]?.state || 'unknown';
  }

  function describe(graph, id) {
    const task = graph.byId.get(id);
    if (task) return { id, title: task.title, kind: 'member', counted: true, status: task.status, state: stateOf(graph, task) };
    const outside = graph.outside.get(id);
    if (outside) return { id, title: outside.title, kind: 'outside', counted: false, status: outside.status, state: '' };
    const kind = graph.missing.includes(id) ? 'unavailable' : 'outside';
    return { id, title: null, kind, counted: false, status: '', state: '' };
  }

  function successorsOf(graph) {
    const next = new Map();
    graph.tasks.filter(isOpen).forEach(task => {
      openPrerequisites(graph, task).forEach(id => {
        if (!next.has(id)) next.set(id, []);
        next.get(id).push(task.id);
      });
    });
    next.forEach(list => list.sort(byNumber));
    return next;
  }

  function downstreamCount(context, id) {
    if (context.counts.has(id)) return context.counts.get(id);
    const found = new Set();
    const queue = [...(context.next.get(id) || [])];
    while (queue.length) {
      const key = queue.shift();
      if (key === id || found.has(key)) continue;
      found.add(key);
      queue.push(...(context.next.get(key) || []));
    }
    const count = [...found].filter(key => context.graph.byId.has(key)).length;
    context.counts.set(id, count);
    return count;
  }

  function contextOf(tasks, summary) {
    const graph = graphOf(tasks || [], summary);
    return { graph, next: successorsOf(graph), counts: new Map(), seen: new Set() };
  }

  function expand(context, id, path) {
    const direct = context.next.get(id) || [];
    const node = { ...describe(context.graph, id), affected: downstreamCount(context, id), shared: direct.length > 1 };
    if (path.includes(id)) return { ...node, children: [], repeat: false, loop: true };
    if (context.seen.has(id)) return { ...node, children: [], repeat: true, loop: false };
    context.seen.add(id);
    const children = direct.map(child => expand(context, child, [...path, id]));
    return { ...node, children, repeat: false, loop: false };
  }

  function waitsOnOthers(graph, id) {
    const task = graph.byId.get(id);
    return Boolean(task && isOpen(task) && openPrerequisites(graph, task).length);
  }

  function rankedBlockers(context) {
    const rank = (a, b) => downstreamCount(context, b) - downstreamCount(context, a) || byNumber(a, b);
    return [...context.next.keys()].sort(rank);
  }

  function forest(tasks, summary) {
    const context = contextOf(tasks, summary);
    const ranked = rankedBlockers(context);
    const roots = ranked.filter(id => !waitsOnOthers(context.graph, id)).map(id => expand(context, id, []));
    ranked.forEach(id => {
      if (!context.seen.has(id)) roots.push(expand(context, id, []));
    });
    const blockers = ranked.map(id => {
      const direct = context.next.get(id);
      return { ...describe(context.graph, id), affected: downstreamCount(context, id), direct, shared: direct.length > 1 };
    });
    return { roots, blockers };
  }

  function readinessOf(graph, task, open) {
    if (!task) return 'unknown';
    if (!isOpen(task)) return 'closed';
    if (open.length) return 'waiting';
    const state = stateOf(graph, task);
    if (state === 'executable') return 'eligible';
    if (state === 'running') return 'running';
    return task.depends_on?.length ? 'cleared' : 'not_ready';
  }

  function focus(tasks, summary, id) {
    const context = contextOf(tasks, summary);
    const graph = context.graph;
    const task = graph.byId.get(id);
    const open = task ? openPrerequisites(graph, task) : [];
    const listed = [...new Set([...(task?.depends_on || []), ...open])].sort(byNumber);
    const blockers = listed.map(key => ({ ...describe(graph, key), open: open.includes(key) }));
    return { ticket: describe(graph, id), blockers, readiness: readinessOf(graph, task, open), impact: expand(context, id, []) };
  }

  function involved(tasks, summary) {
    const context = contextOf(tasks, summary);
    const ids = new Set(context.next.keys());
    context.next.forEach(list => list.forEach(id => ids.add(id)));
    (tasks || []).filter(task => task.depends_on?.length).forEach(task => ids.add(task.id));
    return ids;
  }

  const api = { forest, focus, involved };
  root.WorkbenchDependencyTree = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
