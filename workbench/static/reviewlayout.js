'use strict';
(function (root) {
  // BENCH-121: a review screen reads title, decision buttons, acceptance criteria, then the rest.
  function acceptanceSection(el, text) {
    if (!text) return [];
    return [el('h3', 'Acceptance criteria', 'review-section-title'), el('div', text, 'review-acceptance')];
  }

  function arrange({ header, decision, acceptance, rest }) {
    return [...header, decision, ...acceptance, ...rest];
  }

  const api = { acceptanceSection, arrange };
  root.WorkbenchReviewLayout = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
