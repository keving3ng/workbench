'use strict';
(function (root) {
  function headingCount(state, loadedRows, serverCounts) {
    const exact = serverCounts?.[state];
    return typeof exact === 'number' ? exact : loadedRows.length;
  }

  async function fetchPage(api, view, query, limit) {
    if (view !== 'tasks') return { items: [], more: false };
    const items = [];
    const params = new URLSearchParams(query);
    params.set('view', 'list');
    while (items.length <= limit) {
      const size = Math.min(500, limit + 1 - items.length);
      params.set('limit', String(size));
      params.set('offset', String(items.length));
      const batch = (await api('/tasks?' + params)).items;
      items.push(...batch);
      if (batch.length < size) break;
    }
    return { items: items.slice(0, limit), more: items.length > limit };
  }

  const api = { headingCount, fetchPage };
  root.WorkbenchTaskGroups = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
