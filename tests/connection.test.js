'use strict';
const test = require('node:test'), assert = require('node:assert/strict');
const Connection = require('../workbench/static/connection.js');

const answer = (status, text) => ({ ok: status < 400, status, text: async () => text });

test('BENCH-264, BENCH-265: a dropped, hung or unreadable answer each gets its own plain message', async () => {
  const hung = Object.assign(new Error('signal timed out'), { name: 'TimeoutError' });
  const cases = [
    [async () => { throw new TypeError('Failed to fetch'); }, /^Can't reach Workbench$/],
    [async () => { throw hung; }, /too long to answer/],
    [async () => answer(502, '<html>'), /Can't reach Workbench \(HTTP 502\)/],
    [async () => answer(200, ''), /can't read \(HTTP 200\)/],
  ];
  for (const [request, message] of cases) {
    await assert.rejects(Connection.exchange(request), error => error.unreachable && message.test(error.message));
  }
});

test('BENCH-265: a stale save is explained in plain words and other refusals keep the server message', () => {
  const stale = Connection.refusal(answer(409), { code: 'stale_version', error: 'version 1 is stale. Re-read the task' });
  assert.equal(stale.message, Connection.STALE_MESSAGE);
  assert.equal(stale.status, 409);
  assert.equal(Connection.refusal(answer(400), { error: 'title is required' }).message, 'title is required');
});

test('BENCH-264: one failed optional read keeps its fallback and is still reported', async () => {
  const optional = Connection.createOptionalReads();
  assert.equal(await optional.read(Promise.resolve('counts'), null), 'counts');
  assert.equal(optional.firstFailure(), undefined);
  assert.deepEqual(await optional.read(Promise.reject(new Error('Internal error')), []), []);
  assert.equal(optional.firstFailure().message, 'Internal error');
});

test('BENCH-265: after a lost reply the saved comment is found instead of being sent twice', async () => {
  const saved = [];
  let replyLost = true;
  const submit = Connection.createOnceSender({
    send: async text => {
      saved.push(text);
      if (replyLost) throw Object.assign(new Error('lost'), { unreachable: true });
      return text;
    },
    findSaved: async text => saved.find(entry => entry === text),
  });
  await assert.rejects(submit('hello'));
  assert.equal(await submit('hello'), 'hello');
  assert.deepEqual(saved, ['hello']);
  replyLost = false;
  await submit('something else');
  assert.deepEqual(saved, ['hello', 'something else']);
});

test('BENCH-264: blocked browser storage reads as empty instead of throwing', () => {
  const storage = Connection.safeStorage(() => { throw new Error('SecurityError'); });
  storage.setItem('key', 'value');
  assert.equal(storage.getItem('key'), null);
});

test('BENCH-264: a page row can tell a failed read from one that needs a sign-in', async () => {
  const failed = await Connection.settle(async () => { throw new TypeError('Failed to fetch'); });
  const denied = await Connection.settle(async () => answer(403, '{}'));
  const loaded = await Connection.settle(async () => answer(200, '[1]'));
  assert.deepEqual([failed, denied, loaded].map(entry => [entry.loaded, entry.denied]), [[false, false], [false, true], [true, false]]);
  assert.deepEqual(loaded.result, [1]);
});

test('BENCH-265: a large upload gets longer to finish than a small save', () => {
  const megabyte = 1024 * 1024;
  const slowLineMs = megabyte / 15;
  assert.ok(Connection.timeoutFor('POST', megabyte) > slowLineMs);
  assert.ok(Connection.timeoutFor('POST') < Connection.timeoutFor('POST', megabyte));
});

test('BENCH-264: a page whose reads failed keeps trying until every read answers, then stops', async () => {
  const answers = [false, false, true];
  const scheduled = [];
  const attempt = async () => answers.shift();
  await Connection.keepTrying(attempt, again => scheduled.push(again));
  while (scheduled.length < 3 && answers.length) await scheduled.at(-1)();
  assert.equal(answers.length, 0);
  assert.equal(scheduled.length, 2);
});
