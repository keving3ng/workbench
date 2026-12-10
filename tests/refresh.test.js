'use strict';
const test = require('node:test'), assert = require('node:assert/strict');
const Refresh = require('../workbench/static/refresh.js');

function setup({ markers, hidden = false }) {
  const log = { redraws: 0, failures: [], recoveries: 0 };
  const queue = [...markers];
  const refresher = Refresh.createRefresher({
    fetchMarker: async () => {
      const next = queue.shift();
      if (next instanceof Error) throw next;
      return next;
    },
    redraw: async () => { log.redraws += 1; },
    pageHidden: () => hidden,
    onFailure: (error, first) => log.failures.push([error.message, first]),
    onRecovered: () => { log.recoveries += 1; },
  });
  return { refresher, log };
}

test('BENCH-106: an unchanged marker causes no redraw; a changed one redraws once', async () => {
  const { refresher, log } = setup({ markers: ['7', '7', '8', '8'] });
  refresher.remember('7');
  const results = [];
  for (let poll = 0; poll < 4; poll += 1) results.push(await refresher.tick());
  assert.deepEqual(results, ['unchanged', 'unchanged', 'redrawn', 'unchanged']);
  assert.equal(log.redraws, 1);
});

test('BENCH-106: a hidden page is not polled, and a failed refresh is reported once then recovery is announced', async () => {
  const hidden = setup({ markers: ['1'], hidden: true });
  assert.equal(await hidden.refresher.tick(), 'hidden');
  const { refresher, log } = setup({ markers: [new Error('offline'), new Error('offline'), '1'] });
  refresher.remember('1');
  assert.deepEqual([await refresher.tick(), await refresher.tick(), await refresher.tick()], ['failed', 'failed', 'unchanged']);
  assert.deepEqual(log.failures, [['offline', true], ['offline', false]]);
  assert.equal(log.recoveries, 1);
});

test('BENCH-106: a failed redraw is retried on the next poll, not forgotten', async () => {
  let attempts = 0;
  const refresher = Refresh.createRefresher({
    fetchMarker: async () => '2',
    redraw: async () => { attempts += 1; if (attempts === 1) throw new Error('load failed'); },
    pageHidden: () => false,
    onFailure: () => {},
    onRecovered: () => {},
  });
  refresher.remember('1');
  assert.equal(await refresher.tick(), 'failed');
  assert.equal(await refresher.tick(), 'redrawn');
  assert.equal(await refresher.tick(), 'unchanged');
});
