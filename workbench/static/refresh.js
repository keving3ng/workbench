'use strict';
(function (root) {
  // BENCH-106: the page redraws only when the server says something changed. The poll asks for one
  // cheap change marker; an unchanged marker costs no DOM work. Expanded review text and typed
  // feedback survive a redraw through keyed state (reviewtext.js, reviewdecision.js drafts), so the
  // refresh never has to skip while the reader is busy.
  function createRefresher({ fetchMarker, redraw, pageHidden, onFailure, onRecovered }) {
    let known = null;
    let failing = false;

    // Called when a load has rendered what the server showed at `marker`.
    function remember(marker) {
      known = marker;
    }

    // One poll. Resolves to 'hidden', 'unchanged', 'redrawn' or 'failed'.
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
