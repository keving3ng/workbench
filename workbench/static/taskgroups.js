'use strict';
(function (root) {
  // Heading count for a status group in the task list (BENCH-117). The list only holds the rows
  // loaded so far, so the heading uses the server's exact per-status count when it has one.
  function headingCount(state, loadedRows, serverCounts) {
    const exact = serverCounts?.[state];
    return typeof exact === 'number' ? exact : loadedRows.length;
  }

  const api = { headingCount };
  root.WorkbenchTaskGroups = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
