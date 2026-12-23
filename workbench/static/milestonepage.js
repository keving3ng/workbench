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
    ['running', 'Running'],
    ['blocked', 'Blocked'],
    ['waiting_on_dependencies', 'Waiting on other tickets'],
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
    check: 'Check'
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
        hooks.selectTab(key);
      };
      return tab;
    });
    list.onkeydown = event => {
      const index = TABS.findIndex(([key]) => key === state.tab);
      const moves = { ArrowRight: index + 1, ArrowLeft: index - 1 + TABS.length, Home: 0, End: TABS.length - 1 };
      if (!(event.key in moves)) return;
      event.preventDefault();
      hooks.selectTab(TABS[moves[event.key] % TABS.length][0], true);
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

  function ticketRow(doc, task, hooks) {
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
    const total = groups.reduce((sum, group) => sum + group.tasks.length, 0);
    panel.append(make(doc, 'p', `${total} of ${(m.tasks || []).length} tickets shown`, 'muted'));
    groups.forEach(group => {
      const box = make(doc, 'section', undefined, 'milestone-ticket-group');
      box.setAttribute('aria-label', group.label);
      const list = make(doc, 'ul', undefined, 'milestone-ticket-list');
      group.tasks.forEach(task => list.append(ticketRow(doc, task, hooks)));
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

  function waitReasons(task, children) {
    const reasons = [];
    if (task.depends_on?.length) {
      const open = task.blocked_by || [];
      const still = open.length ? ' · still open: ' + open.join(', ') : ' · all finished';
      reasons.push(`Needs ${task.depends_on.join(', ')}${still}`);
    }
    if (children.length) reasons.push('Waits on its own tickets: ' + children.join(', '));
    return reasons.join(' · ');
  }

  function dependencies(doc, panel, m, hooks) {
    const all = m.tasks || [];
    const waiting = all.filter(isOpen).map(task => ({ task, children: openChildIds(all, task) }))
      .filter(({ task, children }) => task.depends_on?.length || children.length);
    const list = make(doc, 'ul', undefined, 'milestone-ticket-list');
    waiting.forEach(({ task, children }) => {
      const row = make(doc, 'li', undefined, 'milestone-ticket');
      row.dataset.taskId = task.id;
      row.append(ticketLink(doc, hooks, task.id, `${task.id} · ${task.title}`, 'milestone-ticket-link'));
      row.append(make(doc, 'span', waitReasons(task, children), 'milestone-ticket-reason'));
      list.append(row);
    });
    panel.append(make(doc, 'h3', 'Open tickets that wait on others'), waiting.length ? list : make(doc, 'p', 'No open ticket waits on another.', 'muted'));
    const outside = m.summary?.external_blockers || [];
    if (outside.length) panel.append(make(doc, 'p', 'Waiting on outside tickets: ' + outside.map(b => b.id).join(', '), 'milestone-summary-line'));
    if (m.summary?.cycles?.length) panel.append(make(doc, 'p', 'Dependency loop: ' + m.summary.cycles.join(', '), 'milestone-summary-line'));
  }

  function analytics(doc, panel, m) {
    if (!m.summary) {
      panel.append(make(doc, 'p', 'Counts unavailable', 'milestone-counts-unknown'));
      return;
    }
    const table = make(doc, 'table', undefined, 'milestone-counts');
    const caption = make(doc, 'caption', 'Open tickets by state');
    table.append(caption);
    GROUPS.slice(0, 6).forEach(([key, label]) => {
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
    return FALLBACKS[state.tab](doc, panel, m, hooks);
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
