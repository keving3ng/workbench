'use strict';
(function (root) {
  // BENCH-149: the blocked page groups tickets by why they are blocked, using the existing blocker
  // fields (cause, resolution.owner, resolution.task_id) and the linked tickets the list row carries.
  const SECTIONS = [
    { key: 'you', title: 'Waiting on you' },
    { key: 'repeat', title: 'Keeps coming back' },
    { key: 'check', title: 'Needs a check' },
    { key: 'ticket', title: 'Waiting on another ticket' },
    { key: 'outside', title: 'Outside party or external system' },
    { key: 'other', title: 'Other' },
  ];
  const STALE_SECONDS = 7 * 86400;
  const FINISHED = new Set(['done', 'cancelled']);

  function linkedTickets(task) {
    if (task.prerequisites?.length) return task.prerequisites;
    const ids = [...(task.blocked_by || []), task.blocker?.resolution?.task_id].filter(Boolean);
    return [...new Set(ids)].map(id => ({ id, title: '', status: null }));
  }

  function sectionKey(task) {
    const cause = task.blocker?.cause;
    const owner = task.blocker?.resolution?.owner;
    // BENCH-157: the sweep stopped reopening this block after its third expiry with the same reason.
    if (task.blocker?.keeps_coming_back) return 'repeat';
    if (owner === 'user' || owner === 'shared' || cause === 'user_input') return 'you';
    if (cause === 'verification') return 'check';
    const waitsOnTicket = cause === 'dependency' || !task.blocker;
    if (waitsOnTicket && linkedTickets(task).length) return 'ticket';
    if (cause === 'external_system' || owner === 'external_party' || owner === 'dependency_owner') return 'outside';
    return 'other';
  }

  // True when every linked ticket is finished, so the block should be lifted.
  function prerequisitesDone(task) {
    const linked = linkedTickets(task);
    return linked.length > 0 && linked.every(item => FINISHED.has(item.status));
  }

  function isStale(task, nowSeconds) {
    return Number.isFinite(task.updated_at) && nowSeconds - task.updated_at >= STALE_SECONDS;
  }

  // Non-empty sections in page order: [{key, title, tasks}].
  function group(tasks) {
    const buckets = Object.fromEntries(SECTIONS.map(section => [section.key, []]));
    for (const task of tasks) buckets[sectionKey(task)].push(task);
    return SECTIONS.map(section => ({ ...section, tasks: buckets[section.key] })).filter(section => section.tasks.length);
  }

  // The one-line note under a row: what the user must do, or the linked tickets with their status.
  function note(task, key, names) {
    if (key === 'you') {
      const action = task.blocker?.resolution?.user_action;
      return action ? 'You need to: ' + action : '';
    }
    if (key === 'repeat') return 'Blocked for the same reason three times; the check-again date was dropped';
    if (key !== 'ticket') return '';
    const describe = item => [item.id, item.title, names[item.status] || item.status || 'unknown'].filter(Boolean).join(' · ');
    return 'Waiting on ' + linkedTickets(task).map(describe).join('; ');
  }

  // deps: el(tag, text, className), dot(state), names, taskRow(task), nowSeconds.
  function render(deps, tasks) {
    const nodes = [];
    for (const section of group(tasks)) {
      const heading = deps.el('div', undefined, 'group-title blocked-section');
      heading.dataset.section = section.key;
      heading.append(deps.dot('blocked'), deps.el('span', section.title), deps.el('span', String(section.tasks.length), 'count'));
      nodes.push(heading);
      for (const task of section.tasks) nodes.push(row(deps, task, section.key));
    }
    return nodes;
  }

  function row(deps, task, key) {
    const wrap = deps.el('div', undefined, 'blocked-row');
    wrap.dataset.section = key;
    wrap.append(deps.taskRow(task));
    const flags = deps.el('div', undefined, 'blocked-note');
    const text = note(task, key, deps.names);
    if (text) flags.append(deps.el('span', text, 'blocked-note-text'));
    if (key === 'ticket' && prerequisitesDone(task)) {
      const done = deps.el('span', 'Prerequisite done — should be unblocked', 'blocked-flag prerequisite-done');
      done.title = 'Every linked ticket is finished; move this ticket out of Blocked';
      flags.append(done);
    }
    if (isStale(task, deps.nowSeconds)) {
      const stale = deps.el('span', 'Stale', 'blocked-flag stale');
      stale.title = 'No update in 7 or more days';
      flags.append(stale);
    }
    if (flags.children.length) wrap.append(flags);
    return wrap;
  }

  const api = { SECTIONS, sectionKey, prerequisitesDone, isStale, group, note, render };
  root.WorkbenchBlockedSections = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
