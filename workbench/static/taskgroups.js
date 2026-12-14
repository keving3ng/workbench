'use strict';
(function (root) {
  // Heading count for a status group in the task list (BENCH-117). The list only holds the rows
  // loaded so far, so the heading uses the server's exact per-status count when it has one.
  function headingCount(state, loadedRows, serverCounts) {
    const exact = serverCounts?.[state];
    return typeof exact === 'number' ? exact : loadedRows.length;
  }

  // BENCH-142: only the task view shows the task list, so other views skip the request; the list asks
  // for the short row fields (view=list) and the detail dialog loads the long text when a task opens.
  // Fetches limit+1 rows in pages of up to 500 so the caller can tell whether more remain.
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
