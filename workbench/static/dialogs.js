'use strict';
(function (root) {
  // A click on the dialog element itself, outside its box, is a click on the backdrop.
  function isBackdropClick(dialog, event) {
    if (!dialog || !dialog.open || event.target !== dialog || dialog.dataset?.submitting === 'true') return false;
    if (dialog.querySelector?.('button[type="submit"]:disabled')) return false;
    if (typeof dialog.getBoundingClientRect !== 'function') return true;
    const bounds = dialog.getBoundingClientRect();
    if (!bounds || (bounds.width === 0 && bounds.height === 0)) return true;
    const outsideX = event.clientX < bounds.left || event.clientX > bounds.right;
    const outsideY = event.clientY < bounds.top || event.clientY > bounds.bottom;
    return outsideX || outsideY;
  }

  function bindBackdropClose(dialog) {
    if (!dialog) return;
    dialog.addEventListener('click', event => {
      if (isBackdropClick(dialog, event)) dialog.close();
    });
  }

  const api = { isBackdropClick, bindBackdropClose };
  root.WorkbenchDialogs = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
