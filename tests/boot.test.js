'use strict';
const test = require('node:test'), assert = require('node:assert/strict');
const { createScriptRecovery } = require('../workbench/static/boot.js');

test('BENCH-264: failed scripts are reported, then the page reloads once all of them answer and no text is being typed', async () => {
  const down = new Set(['/app.js', '/labels.js']), shown = [], retries = [], refused = async () => { throw new TypeError('Failed to fetch'); };
  let typing = true, reloads = 0;
  const scriptFailed = createScriptRecovery({
    showMessage: message => shown.push(message),
    request: async source => (source === '/app.js' && down.has(source) ? refused() : { ok: !down.has(source) }),
    schedule: retry => retries.push(retry), hasTypedText: () => typing, reload: () => { reloads += 1; },
  });
  ['/app.js', '/labels.js'].forEach(scriptFailed);
  assert.match(shown[0], /did not load/);
  assert.equal(retries.length, 1);
  for (const change of [() => {}, () => down.delete('/app.js'), () => down.clear(), () => { typing = false; }]) {
    assert.equal(reloads, 0);
    change();
    await retries.pop()();
  }
  assert.deepEqual([reloads, retries.length], [1, 0]);
});
