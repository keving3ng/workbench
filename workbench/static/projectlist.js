'use strict';
(function (root) {
  const HELD = [['paused', 'Paused'], ['archived', 'Archived']];
  const SORTS = [
    { key: 'updated', label: 'Last activity', symbol: '⇅', description: 'latest ticket, comment or document change first' },
    { key: 'name', label: 'A–Z', symbol: '↓', description: 'by name, A to Z' },
    { key: 'name_desc', label: 'Z–A', symbol: '↑', description: 'by name, Z to A' },
    { key: 'active', label: 'Most active', symbol: '★', description: 'most open tickets first' },
    { key: 'created', label: 'Newest', symbol: '✦', description: 'by date created, newest first' },
  ];

  function sortAt(key, step) {
    const index = Math.max(0, SORTS.findIndex(mode => mode.key === key));
    return SORTS[(index + step) % SORTS.length];
  }

  function nextSort(key) {
    return sortAt(key, 1).key;
  }

  function showSort(button, hint, key) {
    const current = sortAt(key, 0);
    button.textContent = current.symbol;
    button.setAttribute('aria-label', `Sort projects: ${current.label}. Switch to ${sortAt(key, 1).label}.`);
    button.setAttribute('aria-describedby', hint.id);
    hint.textContent = `${current.label}: ${current.description}.`;
  }

  function split(items) {
    const active = [];
    const held = { paused: [], archived: [] };
    items.forEach(project => (held[project.status] || active).push(project));
    const groups = HELD.map(([status, label]) => ({ status, label, items: held[status] }));
    return { active, groups: groups.filter(group => group.items.length) };
  }

  function render(parent, items, deps) {
    const { active, groups } = split(items);
    active.forEach(project => parent.append(deps.row(project)));
    groups.forEach(group => {
      const details = deps.el('details', undefined, 'project-group ' + group.status);
      details.open = deps.isOpen(group);
      details.append(deps.el('summary', `${group.label} (${group.items.length})`, 'project-group-summary'));
      group.items.forEach(project => details.append(deps.row(project)));
      details.ontoggle = () => deps.setOpen(group.status, details.open);
      parent.append(details);
    });
  }

  const api = { split, render, SORTS, nextSort, showSort };
  root.WorkbenchProjectList = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
