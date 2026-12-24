const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Node {
  constructor(tagName) {
    this.tagName = tagName;
    this.children = [];
    this.textContent = '';
    this.className = '';
    this.open = false;
    this.html = '';
  }
  set innerHTML(value) {
    this.html = value;
    this.children = [new Node('span'), new Node('span'), new Node('span'), new Node('span')];
  }
  get innerHTML() { return this.html; }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren() { this.children = []; }
  addEventListener() {}
}

function flushPromises() {
  return new Promise((resolve) => setImmediate(resolve));
}

function loadDashboard(entries) {
  const byId = { 'dash-categories': new Node('div'), 'dash-status': new Node('p'), 'dash-retry': new Node('button') };
  const document = {
    getElementById: (id) => byId[id],
    createElement: (tag) => new Node(tag),
  };
  const context = {
    document,
    AbortSignal: { timeout: () => undefined },
    fetch: async () => ({}),
    console,
    WorkbenchConnection: {
      timeoutFor: () => 1000,
      readWorkbench: async () => ({ loaded: true, result: { okrs: entries } }),
    },
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('workbench/static/okr_dashboard.js', 'utf8'), context);
  return { context, host: byId['dash-categories'], retry: byId['dash-retry'] };
}

function madeUpEntries(count, categories) {
  return Array.from({ length: count }, (_, number) => ({
    title: `OKR ${number}`,
    category: `Category ${number % categories}`,
    unit: '%',
    target: 50,
    direction: 'higher',
    value: number % 3 === 0 ? 10 : 90,
    day: '2026-12-23',
    age_hours: 3,
  }));
}

test('sixty made-up OKRs in eight categories render every tile, grouped and folded', async () => {
  const { context, host } = loadDashboard(madeUpEntries(60, 8));
  await flushPromises();
  const categories = host.children;
  assert.equal(categories.length, 8);
  const tiles = categories.reduce((sum, category) => sum + category.children[1].children.length, 0);
  assert.equal(tiles, 60);
});

test('a category opens only when one of its OKRs is off target', async () => {
  const entries = [
    { title: 'Good', category: 'Calm', unit: '%', target: 50, direction: 'higher', value: 90, day: 'd', age_hours: 1 },
    { title: 'Bad', category: 'Busy', unit: '%', target: 50, direction: 'higher', value: 10, day: 'd', age_hours: 1 },
  ];
  const { context, host } = loadDashboard(entries);
  await flushPromises();
  const categories = host.children;
  const byName = Object.fromEntries(categories.map((node) => [node.children[0].textContent, node]));
  assert.equal(byName['Calm · 1 OKRs · nothing off target'].open, false);
  assert.equal(byName['Busy · 1 OKRs · 1 off target'].open, true);
});

test('an OKR with no value says so instead of showing zero', async () => {
  const entries = [{ title: 'Empty', category: 'X', unit: 's', target: null, direction: null, value: null, day: null, age_hours: null }];
  const { context, host } = loadDashboard(entries);
  await flushPromises();
  const tile = host.children[0].children[1].children[0];
  assert.equal(tile.children[1].textContent, 'No value yet');
  assert.equal(tile.children[3].textContent, 'no recording');
});
