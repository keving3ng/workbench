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

  // BENCH-122: items needing a decision (queue, then the open card) come before the auto-done section.
  // BENCH-125: tasks whose approval would be refused sit in a collapsed section after them.
  function arrangePage({ queue, card, waiting, autoDone }) {
    return [queue, card, waiting, autoDone].filter(Boolean);
  }

  const api = { acceptanceSection, arrange, arrangePage };
  root.WorkbenchReviewLayout = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
