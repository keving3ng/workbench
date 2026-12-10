'use strict';
(function (root) {
  const UNREACHABLE_MESSAGE = "Can't reach Workbench";

  // Parse an API response. A proxy error page is not JSON; report it as unreachable, not as a parse error (BENCH-120).
  async function readJson(response) {
    const text = await response.text();
    try {
      return JSON.parse(text);
    } catch (parseError) {
      const failure = new Error(`${UNREACHABLE_MESSAGE} (HTTP ${response.status})`);
      failure.unreachable = true;
      throw failure;
    }
  }

  const api = { readJson, UNREACHABLE_MESSAGE };
  root.WorkbenchConnection = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
