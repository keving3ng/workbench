'use strict';
(function (root) {
  const UNREACHABLE_MESSAGE = "Can't reach Workbench";
  const TIMEOUT_MESSAGE = 'Workbench took too long to answer';
  const STALE_MESSAGE = 'This changed after you opened it, maybe by your own last save. Copy anything you still need, then reopen it.';
  const READ_TIMEOUT_MS = 20000;
  const WRITE_TIMEOUT_MS = 60000;
  const SLOW_UPLOAD_BYTES_PER_MS = 10;
  const RANDOM_WORDS = 4;

  function unreachable(message, cause) {
    const failure = new Error(message, { cause });
    failure.unreachable = true;
    return failure;
  }

  async function readJson(response) {
    const text = await response.text();
    try {
      return JSON.parse(text);
    } catch (parseError) {
      const reason = response.ok ? "Workbench sent an answer this page can't read" : UNREACHABLE_MESSAGE;
      throw unreachable(`${reason} (HTTP ${response.status})`, parseError);
    }
  }

  function timeoutFor(method, size = 0) {
    return method === 'GET' ? READ_TIMEOUT_MS : WRITE_TIMEOUT_MS + Math.ceil(size / SLOW_UPLOAD_BYTES_PER_MS);
  }

  async function exchange(request) {
    try {
      const response = await request();
      return { response, result: await readJson(response) };
    } catch (error) {
      if (error.unreachable) throw error;
      throw unreachable(error.name === 'TimeoutError' ? TIMEOUT_MESSAGE : UNREACHABLE_MESSAGE, error);
    }
  }

  function refusal(response, result) {
    const failure = new Error(result.code === 'stale_version' ? STALE_MESSAGE : result.error || 'Request failed');
    failure.status = response.status;
    return failure;
  }

  async function settle(request) {
    try {
      const { response, result } = await exchange(request);
      return { loaded: response.ok, denied: [401, 403].includes(response.status), result };
    } catch (error) {
      return { loaded: false, denied: false, error };
    }
  }

  function readWorkbench(path) {
    const signal = AbortSignal.timeout(timeoutFor('GET'));
    const headers = { 'X-Workbench-Request': '1' };
    return settle(() => fetch('/api' + path, { headers, signal }));
  }

  function createOptionalReads() {
    const failures = [];
    async function read(request, fallback) {
      try {
        return await request;
      } catch (error) {
        failures.push(error);
        return fallback;
      }
    }
    return { read, firstFailure: () => failures[0] };
  }

  function createOnceSender({ send, findSaved }) {
    let uncertain = false;
    return async function submit(text) {
      const saved = uncertain ? await findSaved(text) : null;
      if (saved) return saved;
      try {
        return await send(text);
      } catch (error) {
        uncertain = uncertain || Boolean(error.unreachable);
        throw error;
      }
    };
  }

  function requestKey(randomSource) {
    return Array.from(randomSource.getRandomValues(new Uint32Array(RANDOM_WORDS)), word => word.toString(36)).join('-');
  }

  function safeStorage(open) {
    return {
      getItem(key) {
        try {
          return open().getItem(key);
        } catch {
          return null;
        }
      },
      setItem(key, value) {
        try {
          open().setItem(key, value);
        } catch {
          return;
        }
      }
    };
  }

  async function keepTrying(attempt, schedule) {
    if (!(await attempt())) schedule(() => keepTrying(attempt, schedule));
  }

  const api = {
    readJson, timeoutFor, exchange, refusal, settle, readWorkbench, createOptionalReads, createOnceSender, requestKey, safeStorage, keepTrying,
    UNREACHABLE_MESSAGE, TIMEOUT_MESSAGE, STALE_MESSAGE
  };
  root.WorkbenchConnection = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
