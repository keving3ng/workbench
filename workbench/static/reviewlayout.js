'use strict';
(function (root) {
  function acceptanceSection(el, text) {
    if (!text) return [];
    return [el('h3', 'Acceptance criteria', 'review-section-title'), el('div', text, 'review-acceptance')];
  }

  function arrange({ header, decision, acceptance, rest }) {
    return [...header, decision, ...acceptance, ...rest];
  }

  function arrangePage({ queue, card, waiting, closedOnDone, autoDone }) {
    return [queue, card, waiting, closedOnDone, autoDone].filter(Boolean);
  }

  const api = { acceptanceSection, arrange, arrangePage };
  root.WorkbenchReviewLayout = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
