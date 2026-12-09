'use strict';
(function (root) {
  // What the periodic refresh may do right now (BENCH-97). A full redraw would collapse expanded
  // review text and drop typed feedback, so while the reader is busy only the review badge updates.
  function action({ pageHidden, view, dialogOpen, writingReview }) {
    if (pageHidden) return 'none';
    if (view === 'audit' || dialogOpen || writingReview) return 'badge';
    return 'load';
  }

  // True while the review queue has a field in focus or typed-in feedback.
  function isWritingReview(view, fields, activeElement) {
    if (view !== 'reviews') return false;
    return fields.some(field => field === activeElement || field.value.trim() !== '');
  }

  const api = { action, isWritingReview };
  root.WorkbenchRefresh = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
