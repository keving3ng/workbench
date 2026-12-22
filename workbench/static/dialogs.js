'use strict';
(function (root) {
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
      if (isBackdropClick(dialog, event)) requestClose(dialog);
    });
  }

  const TEXT_FIELDS = 'textarea,input:not([type]),input[type="text"],input[type="url"],input[type="number"]';
  const guards = new WeakMap();

  function guardTypedText(dialog, confirmDiscard) {
    const originals = new Map();
    dialog.addEventListener('focusin', ({ target }) => {
      if (target.matches(TEXT_FIELDS) && !originals.has(target)) originals.set(target, target.value);
    });
    dialog.addEventListener('close', () => originals.clear());
    const hasTypedText = () => Array.from(originals).some(([field, value]) => dialog.contains(field) && field.value !== value);
    const discardAllowed = () => !hasTypedText() || confirmDiscard('Discard what you typed?');
    guards.set(dialog, discardAllowed);
    dialog.addEventListener('cancel', event => {
      if (event.target === dialog && !discardAllowed()) event.preventDefault();
    });
  }

  function mayClose(dialog) {
    const guard = guards.get(dialog);
    return !guard || guard();
  }

  function requestClose(dialog) {
    if (mayClose(dialog)) dialog.close();
  }

  const api = { isBackdropClick, bindBackdropClose, guardTypedText, mayClose, requestClose };
  root.WorkbenchDialogs = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
