'use strict';
(function (root) {
  const RETRY_MS = 15000;
  const ANSWER_TIMEOUT_MS = 10000;
  const MESSAGE = 'Part of Workbench did not load. Trying again every 15 seconds; this page reloads by itself when the server answers.';

  function createScriptRecovery({ showMessage, request, schedule, hasTypedText, reload }) {
    const missing = new Set();

    async function answers(source) {
      try {
        return (await request(source)).ok;
      } catch {
        return false;
      }
    }

    async function retry() {
      const answered = await Promise.all([...missing].map(answers));
      if (answered.every(Boolean) && !hasTypedText()) reload();
      else schedule(retry, RETRY_MS);
    }

    return function scriptFailed(source) {
      if (!missing.size) schedule(retry, RETRY_MS);
      missing.add(source);
      showMessage(MESSAGE);
    };
  }

  function requestScript(source) {
    return fetch(source, { cache: 'no-store', signal: AbortSignal.timeout(ANSWER_TIMEOUT_MS) });
  }

  function scheduleRetry(retry, delay) {
    setTimeout(retry, delay);
  }

  function hasTypedText(document) {
    const fields = document.querySelectorAll('dialog[open] :is(input, textarea)');
    return [...fields].some(field => field.value !== field.defaultValue);
  }

  function showFailure(note, message) {
    note.textContent = message;
    note.dataset.failed = 'true';
    note.hidden = false;
  }

  function watch(page) {
    const scriptFailed = createScriptRecovery({
      showMessage: message => showFailure(page.document.querySelector('#boot-message'), message),
      request: requestScript,
      schedule: scheduleRetry,
      hasTypedText: () => hasTypedText(page.document),
      reload: () => page.location.reload()
    });
    page.addEventListener('error', event => {
      if (event.target?.tagName === 'SCRIPT') scriptFailed(event.target.src);
    }, true);
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { createScriptRecovery, watch };
  else watch(root);
})(typeof window === 'undefined' ? globalThis : window);
