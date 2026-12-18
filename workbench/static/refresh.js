'use strict';
(function (root) {
  function createRefresher({ fetchMarker, redraw, pageHidden, onFailure, onRecovered }) {
    let known = null;
    let failing = false;

    function remember(marker) {
      known = marker;
    }

    async function tick() {
      if (pageHidden()) return 'hidden';
      try {
        const marker = await fetchMarker();
        const changed = marker !== known;
        if (changed) {
          await redraw();
          known = marker;
        }
        if (failing) {
          failing = false;
          onRecovered();
        }
        return changed ? 'redrawn' : 'unchanged';
      } catch (error) {
        const firstFailure = !failing;
        failing = true;
        onFailure(error, firstFailure);
        return 'failed';
      }
    }

    return { remember, tick };
  }

  const api = { createRefresher };
  root.WorkbenchRefresh = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
