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
    this.dataset = {};
  }
  set innerHTML(value) {
    this.html = value;
    this.children = [new Node('span'), new Node('span'), new Node('span'), new Node('span')];
  }
  get innerHTML() { return this.html; }
  appendChild(child) { this.children.push(child); return child; }
  append(...nodes) { for (const node of nodes) if (typeof node !== 'string') this.children.push(node); }
  remove() {}
  get classList() { return { add() {}, remove() {} }; }
  replaceChildren() { this.children = []; }
  addEventListener() {}
}

function flushPromises() {
  return new Promise((resolve) => setImmediate(resolve));
}

function loadDashboard(entries) {
  const ids = ['dash-categories', 'dash-status', 'dash-retry', 'graph-bar', 'graph-compare', 'graph-range'];
  const byId = Object.fromEntries(ids.map((id) => [id, new Node('div')]));
  const document = {
    getElementById: (id) => byId[id],
    querySelectorAll: () => [],
    createElement: (tag) => new Node(tag),
  };
  const context = {
    document,
    AbortSignal: { timeout: () => undefined },
    fetch: async () => ({}),
    location: { search: '' },
    history: { replaceState: () => undefined },
    URLSearchParams,
    console,
    WorkbenchConnection: {
      timeoutFor: () => 1000,
      readWorkbench: async () => ({ loaded: true, result: { okrs: entries } }),
    },
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('workbench/static/okr_graph.js', 'utf8'), context);
  vm.runInContext(fs.readFileSync('workbench/static/okr_dashboard.js', 'utf8'), context);
  return { context, host: byId['dash-categories'], retry: byId['dash-retry'] };
}

function madeUpEntries(count, categories) {
  return Array.from({ length: count }, (_, n) => ({
    title: `OKR ${n}`, category: `Category ${n % categories}`, unit: '%', target: 50, direction: 'higher',
    value: n % 3 === 0 ? 10 : 90, day: '2026-12-23', age_hours: 3,
  }));
}

test('dashboard renders every OKR, folds categories, opens only off-target ones and says No value yet', async () => {
  const sixty = loadDashboard(madeUpEntries(60, 8));
  await flushPromises();
  assert.equal(sixty.host.children.length, 8);
  assert.equal(sixty.host.children.reduce((sum, category) => sum + category.children[1].children.length, 0), 60);
  const entries = [
    { title: 'Good', category: 'Calm', unit: '%', target: 50, direction: 'higher', value: 90, day: 'd', age_hours: 1 },
    { title: 'Bad', category: 'Busy', unit: '%', target: 50, direction: 'higher', value: 10, day: 'd', age_hours: 1 },
    { title: 'Empty', category: 'X', unit: 's', target: null, direction: null, value: null, day: null, age_hours: null },
  ];
  const { host } = loadDashboard(entries);
  await flushPromises();
  const byName = Object.fromEntries(host.children.map((node) => [node.children[0].textContent, node]));
  assert.equal(byName['Calm · 1 OKRs · nothing off target'].open, false);
  assert.equal(byName['Busy · 1 OKRs · 1 off target'].open, true);
  const tile = byName['X · 1 OKRs · nothing off target'].children[1].children[0];
  assert.equal(tile.children[1].textContent, 'No value yet');
  assert.equal(tile.children[3].textContent, 'no recording');
});
