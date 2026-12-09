'use strict';
(function (root) {
  const COLLAPSE_AT = 1200;

  // Each collapsible remembers, by key, the review text the reader expanded,
  // so a redraw of the review queue keeps it open.
  function create({ el }) {
    const expanded = new Set();

    function showCollapsed(box, toggle, collapsed) {
      box.classList.toggle('collapsed', collapsed);
      toggle.setAttribute('aria-expanded', String(!collapsed));
      toggle.textContent = collapsed ? 'Show the full text' : 'Show less';
    }

    function collapsible(node, length, key) {
      const box = el('div', undefined, 'review-content');
      box.append(node);
      if (length < COLLAPSE_AT) return box;
      const wrap = el('div');
      const toggle = el('button', 'Show the full text', 'secondary review-expand');
      toggle.type = 'button';
      showCollapsed(box, toggle, !expanded.has(key));
      toggle.onclick = () => {
        const collapsed = !box.classList.contains('collapsed');
        showCollapsed(box, toggle, collapsed);
        if (collapsed) expanded.delete(key);
        else expanded.add(key);
      };
      wrap.append(box, toggle);
      return wrap;
    }

    return { collapsible };
  }

  const api = { create };
  root.WorkbenchReviewText = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
