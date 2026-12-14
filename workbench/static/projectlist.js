'use strict';
(function (root) {
  // BENCH-150: active projects carry no status; paused and archived ones sit in
  // collapsed groups at the bottom of the sidebar instead of wearing a badge.
  const HELD = [['paused', 'Paused'], ['archived', 'Archived']];

  function split(items) {
    const active = [];
    const held = { paused: [], archived: [] };
    items.forEach(project => (held[project.status] || active).push(project));
    const groups = HELD.map(([status, label]) => ({ status, label, items: held[status] }));
    return { active, groups: groups.filter(group => group.items.length) };
  }

  // deps: el, row(project) -> node, isOpen(group) -> bool, setOpen(status, open).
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

  const api = { split, render };
  root.WorkbenchProjectList = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
