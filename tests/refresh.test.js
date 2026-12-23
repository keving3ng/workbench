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

test('BENCH-265: a poll that is still waiting is not joined by a second one', async () => {
  let release;
  const refresher = Refresh.createRefresher({
    fetchMarker: () => new Promise(resolve => { release = resolve; }),
    redraw: async () => {}, pageHidden: () => false, onFailure: () => {}, onRecovered: () => {},
  });
  const first = refresher.tick();
  assert.equal(await refresher.tick(), 'busy');
  release('1');
  assert.equal(await first, 'redrawn');
});

function fakePage() {
  const list = { id: 'task-list' };
  const page = { body: {}, nodes: [], getElementById: id => page.nodes.find(node => node.id === id) || null };
  const add = (tagName, attributes, extra = {}) => {
    const node = {
      id: '', tagName, textContent: '', getAttribute: name => attributes[name] ?? null,
      closest: selector => (selector.startsWith('dialog') ? null : list),
      focus: () => { page.activeElement = node; }, setSelectionRange: (...range) => { node.range = range; }, ...extra,
    };
    page.nodes.push(node);
    return node;
  };
  const matches = {
    'details[open]>summary': node => node.parentElement?.open,
    '[data-place]': node => node.getAttribute('data-place') !== null,
  };
  page.querySelectorAll = selector => page.nodes.filter(matches[selector] || (node => node.tagName === selector));
  return { page, add };
}

test('BENCH-266: a redraw keeps the focused row, the caret and open sections', () => {
  const { page, add } = fakePage();
  const draw = order => {
    page.nodes = [];
    page.activeElement = page.body;
    order.forEach(id => add('BUTTON', { 'data-place': id }));
    add('INPUT', { 'aria-label': 'Note on: Which one?' });
    add('SUMMARY', {}, { textContent: 'Technical details', parentElement: { open: false } });
  };
  draw(['APP-1', 'APP-2']);
  page.nodes[1].focus();
  page.nodes[3].parentElement.open = true;
  Refresh.keepingPlace(page, () => draw(['APP-3', 'APP-2', 'APP-1']));
  assert.equal(page.activeElement.getAttribute('data-place'), 'APP-2');
  assert.equal(page.nodes[4].parentElement.open, true);
  Object.assign(page.nodes[3], { selectionStart: 3, selectionEnd: 3 }).focus();
  Refresh.keepingPlace(page, () => draw(['APP-1']));
  assert.equal(page.activeElement.tagName, 'INPUT');
  assert.deepEqual(page.activeElement.range, [3, 3]);
  page.activeElement = page.body;
  Refresh.keepingPlace(page, () => draw(['APP-1']));
  assert.equal(page.activeElement, page.body);
});

test('BENCH-266: focus is dropped when a redraw leaves only another ticket with the same button', () => {
  const { page, add } = fakePage();
  const draw = count => {
    page.nodes = [];
    page.activeElement = page.body;
    for (let index = 0; index < count; index += 1) add('BUTTON', {}, { textContent: 'Done' });
  };
  for (const [before, after] of [[3, 2], [2, 1], [2, 2]]) {
    draw(before);
    page.nodes[1].focus();
    Refresh.keepingPlace(page, () => draw(after));
    assert.equal(page.activeElement, page.body, `${before} to ${after}`);
  }
});

test('BENCH-266: closing a ticket that was opened without focusing its row returns to that row', () => {
  const { page, add } = fakePage();
  const comment = add('TEXTAREA', { 'aria-label': 'Comment' });
  ['APP-1', 'APP-2'].forEach(id => add('BUTTON', { 'data-place': id }));
  const cases = [
    ['nothing was focused', null, 'APP-2'],
    ['the opener was the other row', Refresh.capturePlace(Object.assign(page, { activeElement: page.nodes[1] })), 'APP-1'],
  ];
  for (const [name, place, want] of cases) {
    page.activeElement = page.body;
    Refresh.returnToRow(page, place, 'APP-2');
    assert.equal(page.activeElement.getAttribute('data-place'), want, name);
  }
  comment.focus();
  Refresh.returnToRow(page, null, 'APP-2');
  assert.equal(page.activeElement, comment);
});
