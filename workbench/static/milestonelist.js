'use strict';
(function (root) {
  const SCOPES = [['', 'All scopes'], ['workspace', 'Workspace initiatives'], ['project', 'Project milestones']];
  const LIFECYCLES = [['', 'Open'], ['active', 'Active'], ['planned', 'Planned'], ['done', 'Done'], ['cancelled', 'Cancelled']];
  const ATTENTION = [
    ['', 'Any attention'], ['you', 'Needs you'], ['stuck', 'Nothing can move'], ['startable', 'Can start now'], ['unclear', 'Unclear or partial']
  ];
  const FINISHED = ['done', 'cancelled'];
  const ORDER = ['active workspace', 'active project', 'planned workspace', 'planned project'];

  function isWorkspace(m) {
    return m.project_id === null || m.project_id === undefined;
  }

  function projectIds(m) {
    return [...(m.project_ids || []), ...(m.projects || []).map(p => p.id), ...(m.project_id ? [m.project_id] : [])];
  }

  function searchText(m) {
    return [m.id, m.title, m.description || '', m.outcome || '', ...(m.projects || []).map(p => p.name)].join(' ').toLowerCase();
  }

  function needsAttention(m, attention) {
    const summary = m.summary;
    if (attention === 'unclear') return !summary || summary.partial || summary.states.unknown > 0;
    if (!summary) return false;
    if (attention === 'you') return summary.decisions_for_kevin + summary.actions_for_kevin + summary.states.awaiting_human > 0;
    if (attention === 'stuck') return summary.open > 0 && !summary.next_action && !summary.states.awaiting_release;
    return summary.states.executable > 0;
  }

  function matches(m, filters, project) {
    if (project && !projectIds(m).includes(project)) return false;
    if (filters.query && !searchText(m).includes(filters.query.trim().toLowerCase())) return false;
    if (filters.scope && (filters.scope === 'workspace') !== isWorkspace(m)) return false;
    if (filters.lifecycle && m.status !== filters.lifecycle) return false;
    return !filters.attention || needsAttention(m, filters.attention);
  }

  function rankOf(m) {
    const rank = ORDER.indexOf(`${m.status} ${isWorkspace(m) ? 'workspace' : 'project'}`);
    return rank === -1 ? ORDER.length : rank;
  }

  function arrange(milestones, filters, project) {
    const found = milestones.filter(m => matches(m, filters, project));
    if (filters.lifecycle) return { shown: found, history: [] };
    const current = found.filter(m => !FINISHED.includes(m.status));
    const shown = current.map((m, index) => ({ m, index })).sort((a, b) => rankOf(a.m) - rankOf(b.m) || a.index - b.index).map(item => item.m);
    return { shown, history: found.filter(m => FINISHED.includes(m.status)) };
  }

  function make(doc, tag, text, className) {
    const node = doc.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function link(doc, text, href, open, className) {
    const node = make(doc, 'a', text, className);
    node.href = href;
    node.onclick = event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
      event.preventDefault();
      open();
    };
    return node;
  }

  function scopeText(m) {
    if (!isWorkspace(m)) return m.project_name || (m.projects || []).map(p => p.name).join(' · ') || m.project_id;
    const count = (m.projects || []).length;
    if (!count) return 'Workspace';
    return `Workspace · ${count} project${count === 1 ? '' : 's'}`;
  }

  function heading(doc, m, hooks) {
    const head = make(doc, 'div', undefined, 'milestone-card-heading');
    const title = make(doc, 'h2', undefined, 'milestone-card-title');
    const open = link(doc, m.title, hooks.milestoneHref(m.id, 'overview', ''), () => hooks.openMilestone(m.id, 'overview', ''));
    open.dataset.milestoneId = m.id;
    title.append(open);
    const meta = make(doc, 'div', undefined, 'milestone-card-meta');
    meta.append(make(doc, 'span', m.id, 'ticket-key'), make(doc, 'span', hooks.lifecycle[m.status] || m.status, 'pill'));
    if (m.dispatch_hold_active) meta.append(make(doc, 'span', 'Dispatch hold', 'pill'));
    meta.append(make(doc, 'span', scopeText(m), 'milestone-card-scope'));
    head.append(title, meta);
    return head;
  }

  function progress(doc, m, hooks) {
    const box = make(doc, 'div', undefined, 'milestone-card-progress');
    if (!m.summary) {
      box.append(make(doc, 'p', 'Counts unavailable', 'milestone-card-unknown'));
      return box;
    }
    if (m.summary.members > 0) {
      const bar = make(doc, 'progress');
      bar.max = 100;
      bar.value = m.summary.percent;
      bar.setAttribute('aria-label', `${m.summary.percent}% done`);
      box.append(bar);
    }
    box.append(make(doc, 'p', hooks.summary.progressLine(m.summary), 'document-subtitle'));
    return box;
  }

  function idleText(m) {
    if (!m.summary) return 'Next step unavailable';
    if (m.summary.open > 0) return 'Nothing you can act on yet';
    if (m.summary.members === 0 && !FINISHED.includes(m.status)) return 'Add a first ticket to start this milestone';
    return 'Nothing left to do here';
  }

  function nextStep(doc, m, hooks) {
    const box = make(doc, 'p', undefined, 'milestone-card-next');
    box.append(make(doc, 'span', 'Next', 'eyebrow'));
    const step = m.summary?.next_action;
    if (!step) {
      box.append(make(doc, 'span', idleText(m), 'muted'));
      return box;
    }
    const owner = step.owner === 'kevin' ? 'you' : step.owner;
    box.append(`${hooks.summary.actionName(step.action)} `, link(doc, step.id, hooks.ticketHref(step.id), () => hooks.openTicket(step.id)));
    box.append(` · ${step.title}`, make(doc, 'span', ` · P${step.urgency} · for ${owner}`, 'muted'));
    return box;
  }

  function countLink(doc, m, hooks, text, state) {
    return link(doc, text, hooks.milestoneHref(m.id, 'tickets', state), () => hooks.openMilestone(m.id, 'tickets', state), 'milestone-card-count');
  }

  function counts(doc, m, hooks) {
    const box = make(doc, 'div', undefined, 'milestone-card-counts');
    if (!m.summary) return box;
    const states = hooks.summary.stateCounts(m.summary).filter(part => part.key !== 'awaiting_human');
    states.forEach(part => box.append(countLink(doc, m, hooks, part.text, part.key)));
    const yours = hooks.summary.kevinParts(m.summary);
    const rest = m.summary.states.awaiting_human - m.summary.decisions_for_kevin - m.summary.actions_for_kevin;
    if (rest > 0) yours.push(`${rest} ${yours.length ? 'more ' : ''}waiting on you`);
    yours.forEach(text => box.append(countLink(doc, m, hooks, text, 'awaiting_human')));
    const evidence = hooks.summary.evidenceLine(m.summary);
    if (evidence) box.append(make(doc, 'span', evidence, 'milestone-card-evidence'));
    if (m.summary.partial) {
      const missing = m.summary.missing.length ? ': ' + m.summary.missing.join(', ') : '';
      box.append(make(doc, 'span', 'Some counts are missing' + missing, 'milestone-card-unknown'));
    }
    return box;
  }

  function more(doc, m, hooks) {
    const box = make(doc, 'details', undefined, 'milestone-card-more');
    box.append(make(doc, 'summary', 'Details'));
    const about = m.outcome || m.description;
    if (about) box.append(make(doc, 'p', about, 'muted'));
    const names = (m.projects || []).map(p => p.name);
    if (names.length) box.append(make(doc, 'p', 'Projects: ' + names.join(' · '), 'muted'));
    if (m.target_date) box.append(make(doc, 'p', 'Target ' + m.target_date, 'muted'));
    const outside = m.summary?.external_blockers || [];
    const loops = m.summary?.cycles || [];
    if (outside.length || loops.length) {
      const text = [outside.length ? 'Waiting on outside tickets' : '', loops.length ? 'Dependency loop' : ''].filter(Boolean).join(' · ');
      box.append(link(doc, text, hooks.milestoneHref(m.id, 'dependencies', ''), () => hooks.openMilestone(m.id, 'dependencies', '')));
    }
    const asOf = m.summary?.freshness?.as_of;
    if (asOf) box.append(make(doc, 'p', 'Counted ' + new Date(asOf * 1000).toLocaleString(), 'muted'));
    return box;
  }

  function card(doc, m, hooks) {
    const node = make(doc, 'article', undefined, 'milestone-card');
    node.dataset.milestoneCard = m.id;
    node.append(heading(doc, m, hooks), progress(doc, m, hooks), nextStep(doc, m, hooks), counts(doc, m, hooks), more(doc, m, hooks));
    return node;
  }

  function select(doc, label, name, options, value, change) {
    const node = make(doc, 'select');
    node.name = name;
    node.setAttribute('aria-label', label);
    options.forEach(([key, text]) => {
      const option = make(doc, 'option', text);
      option.value = key;
      node.append(option);
    });
    node.value = value;
    node.onchange = () => change(node.value);
    return node;
  }

  function filterBar(doc, filters, hooks) {
    const bar = make(doc, 'div', undefined, 'milestone-list-filters');
    const change = key => value => hooks.changeFilters({ ...filters, [key]: value });
    bar.append(
      select(doc, 'Filter milestones by scope', 'milestone_scope', SCOPES, filters.scope, change('scope')),
      select(doc, 'Filter milestones by lifecycle', 'milestone_lifecycle', LIFECYCLES, filters.lifecycle, change('lifecycle')),
      select(doc, 'Filter milestones by attention', 'milestone_attention', ATTENTION, filters.attention, change('attention'))
    );
    return bar;
  }

  function historySection(doc, items, hooks, open) {
    const box = make(doc, 'details', undefined, 'milestone-history');
    box.open = open;
    box.ontoggle = () => hooks.toggleHistory(box.open);
    box.append(make(doc, 'summary', `History · ${items.length} done or cancelled`));
    items.forEach(m => box.append(card(doc, m, hooks)));
    return box;
  }

  function nothingMatches(doc, hooks) {
    const box = make(doc, 'div', undefined, 'milestone-list-empty');
    const reset = make(doc, 'button', 'Clear filters', 'secondary');
    reset.type = 'button';
    reset.onclick = hooks.resetFilters;
    box.append(make(doc, 'p', 'No milestones match these filters.'), reset);
    return box;
  }

  const api = { SCOPES, LIFECYCLES, ATTENTION, arrange, card, filterBar, historySection, nothingMatches };
  root.WorkbenchMilestoneList = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
