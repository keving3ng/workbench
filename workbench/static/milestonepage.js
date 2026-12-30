'use strict';
(function (root) {
  const TABS = [
    ['overview', 'Overview'],
    ['tickets', 'Tickets'],
    ['dependencies', 'Dependencies'],
    ['analytics', 'Analytics']
  ];
  const GROUPS = [
    ['awaiting_human', 'Waiting on you'],
    ['executable', 'Can start now'],
    ['stale_evidence', 'Ready, Bullpen check out of date'],
    ['omitted', 'Ready, not checked by Bullpen'],
    ['unsupported', 'Ready, Bullpen cannot run'],
    ['running', 'Running'],
    ['blocked', 'Blocked'],
    ['waiting_on_dependencies', 'Waiting on other tickets'],
    ['awaiting_release', 'Waiting for a release'],
    ['unknown', 'Unclear'],
    ['done', 'Done'],
    ['cancelled', 'Cancelled']
  ];
  const ACTIONS = {
    decide: 'Decide',
    act: 'Do',
    break_cycle: 'Break the loop at',
    resolve_external: 'Unblock outside ticket',
    start: 'Start',
    unblock: 'Unblock',
    lift_hold: 'Lift the hold on',
    spec: 'Write the spec for',
    resume_project: 'Resume the project of',
    check: 'Check',
    clear_preflight: 'Clear what stops Bullpen on',
    start_by_hand: 'Start by hand',
    confirm: 'Wait for a Bullpen check of'
  };
  const renderers = {};

  function tabFrom(value) {
    return TABS.some(([key]) => key === value) ? value : 'overview';
  }

  function groupOf(task, summary) {
    if (task.status === 'done' || task.status === 'cancelled') return task.status;
    return summary?.member_states?.[task.id]?.state || 'unknown';
  }

  function blockerReason(task) {
    if (task.blocker?.reason) return task.blocker.reason;
    if (task.blocked_by?.length) return 'Waits on ' + task.blocked_by.join(', ');
    if (task.waiting?.reason) return task.waiting.reason;
    return task.review_question || '';
  }

  function matches(task, filters, summary) {
    const text = (filters.query || '').trim().toLowerCase();
    if (text && ![task.id, task.title, task.claim_owner || '', blockerReason(task)].some(part => part.toLowerCase().includes(text))) return false;
    if (filters.project && task.project_id !== filters.project) return false;
    if (filters.state === 'open') return !['done', 'cancelled'].includes(task.status);
    return !filters.state || groupOf(task, summary) === filters.state;
  }

  function groupTickets(tasks, filters, summary) {
    const shown = tasks.filter(task => matches(task, filters, summary));
    return GROUPS.map(([key, label]) => ({
      key,
      label,
      tasks: shown.filter(task => groupOf(task, summary) === key).sort((a, b) => a.priority - b.priority || a.id.localeCompare(b.id))
    })).filter(group => group.tasks.length);
  }

  function registerTab(name, renderer) {
    renderers[name] = renderer;
  }

  function make(doc, tag, text, className) {
    const node = doc.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function ticketLink(doc, hooks, id, text, className) {
    const link = make(doc, 'a', text, className);
    link.href = hooks.href(id);
    link.dataset.ticket = id;
    link.onclick = event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
      event.preventDefault();
      hooks.openTicket(id);
    };
    return link;
  }

  function scopeText(m) {
    const names = (m.projects || []).map(p => p.name).join(' · ');
    if (m.project_id) return names || m.project_name || m.project_id;
    return 'Workspace initiative' + (names ? ' · ' + names : '');
  }

  function idleStepText(m) {
    if (!m.summary) return 'Next step unavailable.';
    if (m.summary.states?.awaiting_release) return 'Finished work here is waiting for a release.';
    if (m.summary.open) return 'Nothing you can act on yet.';
    const closed = ['done', 'cancelled'].includes(m.status);
    if (!(m.tasks || []).length && !closed) return 'Add a first ticket to start this milestone.';
    return 'Nothing left to do here.';
  }

  function nextAction(doc, m, hooks) {
    const box = make(doc, 'section', undefined, 'milestone-next');
    box.setAttribute('aria-label', 'Highest-impact next action');
    box.append(make(doc, 'span', 'Next action', 'eyebrow'));
    const step = m.summary?.next_action;
    if (!step) {
      box.append(make(doc, 'p', idleStepText(m), 'milestone-next-title'));
      return box;
    }
    const title = make(doc, 'p', undefined, 'milestone-next-title');
    title.append(`${ACTIONS[step.action] || step.action} `, ticketLink(doc, hooks, step.id, step.id), ` · ${step.title}`);
    const unlocks = step.impact ? ` · frees ${step.impact} more` : '';
    box.append(title, make(doc, 'p', `P${step.urgency}${unlocks} · for ${step.owner === 'kevin' ? 'you' : step.owner}`, 'muted'));
    return box;
  }

  function header(doc, m, hooks) {
    const head = make(doc, 'div', undefined, 'milestone-page-header');
    const back = make(doc, 'a', '← Milestones', 'milestone-back');
    back.href = hooks.listHref;
    back.onclick = event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
      event.preventDefault();
      hooks.back();
    };
    const title = make(doc, 'h1', m.title, 'milestone-page-title');
    title.id = 'milestone-page-title';
    title.tabIndex = -1;
    const pills = make(doc, 'div', undefined, 'milestone-page-pills');
    pills.append(make(doc, 'span', hooks.lifecycle[m.status] || m.status, 'pill'));
    if (m.dispatch_hold) pills.append(make(doc, 'span', m.dispatch_hold_active ? 'Dispatch hold' : 'Dispatch hold (lifted)', 'pill'));
    if (m.target_date) pills.append(make(doc, 'span', 'Target ' + m.target_date, 'pill'));
    const actions = make(doc, 'div', undefined, 'detail-actions');
    const edit = make(doc, 'button', 'Edit milestone', 'secondary');
    edit.type = 'button';
    edit.onclick = hooks.edit;
    const add = make(doc, 'button', '+ Add ticket', 'primary');
    add.type = 'button';
    add.disabled = ['done', 'cancelled'].includes(m.status);
    add.onclick = hooks.addTicket;
    actions.append(edit, add);
    head.append(back, make(doc, 'span', `${m.id} / ${scopeText(m)}`, 'eyebrow'), title, pills);
    head.append(...progress(doc, m, hooks), nextAction(doc, m, hooks), actions);
    return head;
  }

  function missingCounts(doc, summary) {
    const ids = summary.missing?.length ? ': ' + summary.missing.join(', ') : '';
    return make(doc, 'p', 'Some counts are missing' + ids, 'milestone-counts-unknown');
  }

  function progress(doc, m, hooks) {
    if (!m.summary) return [make(doc, 'p', 'Counts unavailable', 'milestone-progress-line milestone-counts-unknown')];
    const bar = make(doc, 'progress');
    bar.max = 100;
    bar.value = m.summary.percent;
    bar.setAttribute('aria-label', `${m.summary.percent}% done`);
    const parts = [bar, make(doc, 'p', hooks.summaryLines(m.summary, false)[0] || '', 'milestone-progress-line')];
    if (m.summary.partial) parts.push(missingCounts(doc, m.summary));
    return parts;
  }

  function selectTab(doc, hooks, key, focus) {
    hooks.selectTab(key, focus);
    if (!doc.defaultView.matchMedia('(max-width:720px)').matches) return;
    doc.getElementById('milestone-tab-' + key)?.scrollIntoView({ block: 'start', inline: 'nearest' });
  }

  function tabList(doc, state, hooks) {
    const list = make(doc, 'div', undefined, 'milestone-tabs');
    list.setAttribute('role', 'tablist');
    list.setAttribute('aria-label', 'Milestone sections');
    const tabs = TABS.map(([key, label]) => {
      const tab = make(doc, 'a', label);
      const active = key === state.tab;
      tab.id = 'milestone-tab-' + key;
      tab.href = hooks.tabHref(key);
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-selected', String(active));
      tab.setAttribute('aria-controls', 'milestone-panel');
      tab.tabIndex = active ? 0 : -1;
      if (active) tab.className = 'active';
      tab.onclick = event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
        event.preventDefault();
        selectTab(doc, hooks, key);
      };
      return tab;
    });
    list.onkeydown = event => {
      const index = TABS.findIndex(([key]) => key === state.tab);
      const moves = { ArrowRight: index + 1, ArrowLeft: index - 1 + TABS.length, Home: 0, End: TABS.length - 1 };
      if (!(event.key in moves)) return;
      event.preventDefault();
      selectTab(doc, hooks, TABS[moves[event.key] % TABS.length][0], true);
    };
    list.append(...tabs);
    return list;
  }

  function prose(doc, title, text) {
    const box = make(doc, 'section', undefined, 'detail-section');
    box.append(make(doc, 'h3', title), make(doc, 'div', text || '—', 'prose'));
    return box;
  }

  function overview(doc, panel, m, hooks) {
    const lines = make(doc, 'section', undefined, 'detail-section');
    lines.append(make(doc, 'h3', 'Where it stands'));
    hooks.summaryLines(m.summary, true).forEach(text => lines.append(make(doc, 'p', text, 'milestone-summary-line')));
    const scope = make(doc, 'section', undefined, 'detail-section');
    scope.append(make(doc, 'h3', 'Projects'));
    const names = (m.projects || []).map(p => p.name);
    scope.append(make(doc, 'p', names.length ? names.join(' · ') : 'No projects yet', 'prose'));
    panel.append(prose(doc, 'Description', m.description), prose(doc, 'Desired outcome', m.outcome), scope, lines);
  }

  function filterBar(doc, m, state, hooks) {
    const bar = make(doc, 'div', undefined, 'milestone-ticket-filters');
    const search = make(doc, 'input');
    search.type = 'search';
    search.name = 'ticket_q';
    search.value = state.filters.query;
    search.placeholder = 'Search tickets…';
    search.setAttribute('aria-label', 'Search tickets in this milestone');
    search.oninput = () => hooks.changeFilters({ ...state.filters, query: search.value });
    const project = make(doc, 'select');
    project.name = 'ticket_project';
    project.setAttribute('aria-label', 'Filter tickets by project');
    [['', 'All projects'], ...(m.projects || []).map(p => [p.id, p.name])].forEach(([value, label]) => {
      const option = make(doc, 'option', label);
      option.value = value;
      project.append(option);
    });
    project.value = state.filters.project;
    project.onchange = () => hooks.changeFilters({ ...state.filters, project: project.value });
    const status = make(doc, 'select');
    status.name = 'ticket_state';
    status.setAttribute('aria-label', 'Filter tickets by state');
    [['', 'All states'], ['open', 'All open'], ...GROUPS].forEach(([value, label]) => {
      const option = make(doc, 'option', label);
      option.value = value;
      status.append(option);
    });
    status.value = state.filters.state;
    status.onchange = () => hooks.changeFilters({ ...state.filters, state: status.value });
    bar.append(search, project, status);
    return bar;
  }

  function ticketRow(doc, task, hooks, linked) {
    const row = make(doc, 'li', undefined, 'milestone-ticket');
    row.dataset.taskId = task.id;
    const main = make(doc, 'div', undefined, 'milestone-ticket-main');
    main.append(ticketLink(doc, hooks, task.id, `${task.parent_id ? '↳ ' : ''}${task.id} · ${task.title}`, 'milestone-ticket-link'));
    const reason = blockerReason(task);
    if (reason) main.append(make(doc, 'span', reason, 'milestone-ticket-reason'));
    const facts = make(doc, 'div', undefined, 'milestone-ticket-facts');
    facts.append(make(doc, 'span', 'P' + task.priority, 'priority-pill p' + task.priority));
    facts.append(make(doc, 'span', task.claim_owner || 'Unclaimed', 'muted'));
    facts.append(make(doc, 'span', hooks.statusNames[task.status] || task.status, 'muted'));
    if (linked.has(task.id)) facts.append(focusLink(doc, hooks, task.id, 'tickets'));
    row.append(main, facts);
    return row;
  }

  function tickets(doc, panel, m, state, hooks) {
    panel.append(filterBar(doc, m, state, hooks));
    if (state.missingRow) {
      const text = `${state.missingRow} is no longer in this list. It may have left the milestone or stopped matching the filters.`;
      const note = make(doc, 'p', text, 'milestone-note');
      note.setAttribute('role', 'status');
      panel.append(note);
    }
    const groups = groupTickets(m.tasks || [], state.filters, m.summary);
    const linked = hooks.dependencyTree.involved(m.tasks || [], m.summary);
    const total = groups.reduce((sum, group) => sum + group.tasks.length, 0);
    panel.append(make(doc, 'p', `${total} of ${(m.tasks || []).length} tickets shown`, 'muted'));
    groups.forEach(group => {
      const box = make(doc, 'section', undefined, 'milestone-ticket-group');
      box.setAttribute('aria-label', group.label);
      const list = make(doc, 'ul', undefined, 'milestone-ticket-list');
      group.tasks.forEach(task => list.append(ticketRow(doc, task, hooks, linked)));
      box.append(make(doc, 'h3', `${group.label} · ${group.tasks.length}`), list);
      panel.append(box);
    });
    if (!(m.tasks || []).length) panel.append(make(doc, 'p', 'No tickets yet. Add a ticket or assign existing work from its editor.', 'muted'));
  }

  function isOpen(task) {
    return !['done', 'cancelled'].includes(task.status);
  }

  function openChildIds(tasks, parent) {
    return tasks.filter(task => task.parent_id === parent.id && isOpen(task)).map(task => task.id);
  }

  function waitReasons(task, children, named) {
    const reasons = [];
    if (task.depends_on?.length) {
      const open = task.blocked_by || [];
      const still = open.length ? ' · still open: ' + open.join(', ') : ' · all finished';
      reasons.push(`Needs ${task.depends_on.join(', ')}${still}`);
    }
    if (children.length) reasons.push('Waits on its own tickets: ' + children.join(', '));
    if (named.length) reasons.push('Blocked until ' + named.join(', ') + ' is finished');
    return reasons.join(' · ');
  }

  function count(n, word) {
    return `${n} ${word}${n === 1 ? '' : 's'}`;
  }

  const GROUP_NAMES = Object.fromEntries(GROUPS);
  const KIND_NAMES = { outside: 'Outside this milestone · not counted in progress', unavailable: 'Not available' };
  const UNTITLED = 'Title not available';

  function stateName(node) {
    if (node.kind === 'elsewhere') return `In ${node.milestone || 'no milestone'} · not counted in progress`;
    return KIND_NAMES[node.kind] || GROUP_NAMES[node.state] || node.state;
  }

  function heldUp(node) {
    const here = 'holds up ' + count(node.affected, 'ticket');
    return node.elsewhere ? `${here} · ${node.elsewhere} in other milestones` : here;
  }

  function nodeFacts(node) {
    if (node.loop) return 'Loops back · dependency cycle';
    if (node.repeat) return 'Shown above';
    const parts = [stateName(node)];
    if (node.affected || node.elsewhere) parts.push(heldUp(node));
    if (node.shared) parts.push('shared prerequisite');
    return parts.join(' · ');
  }

  function canFocus(node) {
    return !node.repeat && !node.loop && node.kind !== 'unavailable' && node.kind !== 'elsewhere';
  }

  function focusLink(doc, hooks, id, from) {
    const link = make(doc, 'a', from === 'tickets' ? 'Dependencies' : 'Show chain', 'dependency-focus-link');
    link.href = hooks.focusHref(id, from);
    link.setAttribute('aria-label', `Show what ${id} waits on and holds up`);
    link.onclick = event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
      event.preventDefault();
      hooks.focusTicket(id, from);
    };
    return link;
  }

  function ticketName(doc, hooks, node) {
    if (node.kind === 'unavailable') return make(doc, 'span', node.id, 'dependency-id');
    return ticketLink(doc, hooks, node.id, node.id, 'milestone-ticket-link dependency-id');
  }

  function nodeLine(doc, node, hooks, from) {
    const line = make(doc, 'span', undefined, 'dependency-node dependency-' + node.kind);
    line.dataset.taskId = node.id;
    line.append(ticketName(doc, hooks, node), make(doc, 'span', node.title || UNTITLED, 'dependency-title'));
    line.append(make(doc, 'span', nodeFacts(node), 'dependency-facts'));
    if (canFocus(node)) line.append(focusLink(doc, hooks, node.id, from));
    return line;
  }

  function treeItem(doc, node, hooks, from) {
    const item = make(doc, 'li', undefined, 'dependency-item');
    if (!node.children.length) {
      item.append(nodeLine(doc, node, hooks, from));
      return item;
    }
    const box = make(doc, 'details');
    box.open = true;
    const label = make(doc, 'summary');
    label.append(nodeLine(doc, node, hooks, from));
    box.append(label, treeList(doc, node.children, hooks, 'dependency-branch', from));
    item.append(box);
    return item;
  }

  function treeList(doc, nodes, hooks, className, from) {
    const list = make(doc, 'ul', undefined, className);
    nodes.forEach(node => list.append(treeItem(doc, node, hooks, from)));
    return list;
  }

  function blockerRow(doc, blocker, hooks) {
    const row = make(doc, 'li', undefined, 'milestone-ticket');
    row.dataset.taskId = blocker.id;
    const main = make(doc, 'div', undefined, 'milestone-ticket-main');
    const name = make(doc, 'span', undefined, 'dependency-node');
    name.append(ticketName(doc, hooks, blocker), make(doc, 'span', blocker.title || UNTITLED, 'dependency-title'));
    const held = make(doc, 'span', `${stateName(blocker)} · ${heldUp(blocker)} · directly: `, 'milestone-ticket-reason');
    blocker.direct.forEach((id, index) => held.append(index ? ', ' : '', ticketLink(doc, hooks, id, id)));
    main.append(name, held);
    const facts = make(doc, 'div', undefined, 'milestone-ticket-facts');
    if (blocker.kind !== 'unavailable') facts.append(focusLink(doc, hooks, blocker.id, ''));
    row.append(main, facts);
    return row;
  }

  function waitingList(doc, panel, m, hooks) {
    const all = m.tasks || [];
    const targets = hooks.dependencyTree.resolutionTargets(all, m.summary);
    const waiting = all.filter(isOpen).map(task => ({ task, children: openChildIds(all, task), named: targets.get(task.id) }))
      .filter(({ task, children, named }) => task.depends_on?.length || children.length || named.length);
    const list = make(doc, 'ul', undefined, 'milestone-ticket-list dependency-waiting');
    waiting.forEach(({ task, children, named }) => {
      const row = make(doc, 'li', undefined, 'milestone-ticket');
      row.dataset.taskId = task.id;
      row.append(ticketLink(doc, hooks, task.id, `${task.id} · ${task.title}`, 'milestone-ticket-link'));
      row.append(make(doc, 'span', waitReasons(task, children, named), 'milestone-ticket-reason'));
      list.append(row);
    });
    panel.append(make(doc, 'h3', 'Open tickets that wait on others'), waiting.length ? list : make(doc, 'p', 'No open ticket waits on another.', 'muted'));
  }

  function dependencyNotes(doc, panel, summary) {
    const outside = summary?.external_blockers || [];
    if (outside.length) panel.append(make(doc, 'p', 'Waiting on outside tickets: ' + outside.map(b => b.id).join(', '), 'milestone-summary-line'));
    if (summary?.cycles?.length) panel.append(make(doc, 'p', 'Dependency loop: ' + summary.cycles.join(', '), 'milestone-summary-line'));
    if (summary?.partial) panel.append(make(doc, 'p', 'Some dependency data is incomplete. Tickets you cannot see show only their ID.', 'milestone-note'));
  }

  function dependencyTree(doc, panel, found, hooks) {
    panel.append(make(doc, 'h3', 'What holds up this milestone'));
    if (!found.roots.length) return;
    const outsideNote = found.blockers.some(b => !b.counted) ? ' Outside tickets are shown but not counted in milestone progress.' : '';
    panel.append(make(doc, 'p', `${count(found.blockers.length, 'ticket')} hold up others.${outsideNote}`, 'muted'));
    const tree = treeList(doc, found.roots, hooks, 'dependency-tree', '');
    tree.setAttribute('aria-label', 'Dependency tree: each blocker and the tickets it holds up');
    const list = make(doc, 'ul', undefined, 'milestone-ticket-list dependency-blockers');
    found.blockers.forEach(blocker => list.append(blockerRow(doc, blocker, hooks)));
    panel.append(tree, make(doc, 'h3', 'The same blockers as a list'), list);
  }

  function dependencies(doc, panel, m, hooks, state) {
    if (state?.focus) return dependencyFocus(doc, panel, m, state, hooks);
    dependencyTree(doc, panel, hooks.dependencyTree.forest(m.tasks || [], m.summary), hooks);
    waitingList(doc, panel, m, hooks);
    dependencyNotes(doc, panel, m.summary);
  }

  const READINESS = {
    waiting: 'It waits on the open blockers below.',
    eligible: 'Every prerequisite is finished and it can start now.',
    running: 'Every prerequisite is finished and it is running.',
    unknown: 'This ticket is not in this milestone.'
  };

  function readinessText(found, task) {
    if (READINESS[found.readiness]) return READINESS[found.readiness];
    const state = stateName(found.ticket);
    const why = [state, blockerReason(task)].filter(Boolean).join(' · ');
    if (found.readiness === 'cleared') return 'Its prerequisites are finished, but it cannot start yet: ' + why;
    return state;
  }

  function focusBack(doc, state, hooks) {
    const back = make(doc, 'a', state.focusFrom === 'tickets' ? '← Back to Tickets' : '← All dependencies', 'milestone-back');
    back.href = hooks.unfocusHref;
    back.onclick = event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
      event.preventDefault();
      hooks.unfocus();
    };
    return back;
  }

  function focusBlockers(doc, panel, blockers, hooks) {
    panel.append(make(doc, 'h4', 'Direct blockers'));
    if (!blockers.length) return panel.append(make(doc, 'p', 'It needs no other ticket.', 'muted'));
    const list = make(doc, 'ul', undefined, 'milestone-ticket-list');
    blockers.forEach(blocker => {
      const row = make(doc, 'li', undefined, 'milestone-ticket');
      row.dataset.taskId = blocker.id;
      const name = make(doc, 'span', undefined, 'dependency-node');
      name.append(ticketName(doc, hooks, blocker), make(doc, 'span', blocker.title || UNTITLED, 'dependency-title'));
      const known = blocker.open || blocker.kind === 'member';
      row.append(name, make(doc, 'span', known ? stateName(blocker) : 'Finished', blocker.open ? 'milestone-ticket-reason' : 'muted'));
      list.append(row);
    });
    return panel.append(list);
  }

  function dependencyFocus(doc, panel, m, state, hooks) {
    const found = hooks.dependencyTree.focus(m.tasks || [], m.summary, state.focus);
    const task = (m.tasks || []).find(item => item.id === state.focus);
    const title = make(doc, 'h3', undefined, 'dependency-focus-title');
    title.id = 'dependency-focus-title';
    title.tabIndex = -1;
    title.append(ticketName(doc, hooks, found.ticket), ` · ${found.ticket.title || UNTITLED}`);
    panel.append(focusBack(doc, state, hooks), title, make(doc, 'p', readinessText(found, task), 'milestone-summary-line'));
    focusBlockers(doc, panel, found.blockers, hooks);
    panel.append(make(doc, 'h4', `Holds up ${count(found.impact.affected, 'ticket')} in this milestone`));
    const elsewhere = `It also holds up ${count(found.impact.elsewhere, 'ticket')} in other milestones, not counted in progress.`;
    if (found.impact.elsewhere) panel.append(make(doc, 'p', elsewhere, 'muted'));
    const held = found.impact.children;
    if (!held.length) return panel.append(make(doc, 'p', 'Nothing in this milestone waits on it.', 'muted'));
    return panel.append(treeList(doc, held, hooks, 'dependency-tree', state.focusFrom));
  }

  function analytics(doc, panel, m) {
    if (!m.summary) {
      panel.append(make(doc, 'p', 'Counts unavailable', 'milestone-counts-unknown'));
      return;
    }
    const table = make(doc, 'table', undefined, 'milestone-counts');
    const caption = make(doc, 'caption', 'Open tickets by state');
    table.append(caption);
    GROUPS.slice(0, -2).forEach(([key, label]) => {
      const row = make(doc, 'tr');
      row.append(make(doc, 'th', label), make(doc, 'td', String(m.summary.states?.[key] ?? 0)));
      table.append(row);
    });
    const done = make(doc, 'tr');
    done.append(make(doc, 'th', 'Done'), make(doc, 'td', `${m.summary.done} of ${m.summary.counted}`));
    table.append(done);
    const note = 'Charts will appear here when milestone analytics are ready. These counts come from the milestone summary.';
    panel.append(table);
    if (m.summary.partial) panel.append(missingCounts(doc, m.summary));
    panel.append(make(doc, 'p', note, 'muted'));
  }

  const FALLBACKS = { dependencies, analytics };

  function drawPanel(doc, panel, m, state, hooks) {
    if (state.tab === 'overview') return overview(doc, panel, m, hooks);
    if (state.tab === 'tickets') return tickets(doc, panel, m, state, hooks);
    const custom = renderers[state.tab];
    if (custom) {
      try {
        return custom(panel, m, hooks);
      } catch (error) {
        panel.replaceChildren(make(doc, 'p', `This tab could not load (${error.message}). Showing the basic view.`, 'milestone-note'));
      }
    }
    return FALLBACKS[state.tab](doc, panel, m, hooks, state);
  }

  function render(doc, m, state, hooks) {
    const page = make(doc, 'article', undefined, 'milestone-page');
    page.dataset.milestone = m.id;
    const panel = make(doc, 'div', undefined, 'milestone-panel');
    panel.id = 'milestone-panel';
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', 'milestone-tab-' + state.tab);
    panel.tabIndex = -1;
    drawPanel(doc, panel, m, state, hooks);
    page.append(header(doc, m, hooks), tabList(doc, state, hooks), panel);
    return page;
  }

  function missing(doc, id, hooks) {
    const page = make(doc, 'article', undefined, 'milestone-page');
    const back = make(doc, 'a', '← Milestones', 'milestone-back');
    back.href = hooks.listHref;
    const title = make(doc, 'h1', `${id} is not available`, 'milestone-page-title');
    title.id = 'milestone-page-title';
    title.tabIndex = -1;
    page.append(back, title, make(doc, 'p', 'It may have been removed, or the link is mistyped.', 'muted'));
    return page;
  }

  const api = { TABS, GROUPS, tabFrom, groupTickets, blockerReason, registerTab, render, missing };
  root.WorkbenchMilestonePage = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
