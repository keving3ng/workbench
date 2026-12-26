const fs = require('node:fs');
const vm = require('node:vm');
const { Node, flushPromises } = require('./dom_stub.js');

class Row extends Node {
  set innerHTML(html) {
    this.html = html;
    this.children = [new Node('td'), new Node('td'), new Node('td')];
  }
}

async function loadOkrPage(historyByMetric, reports = {}) {
  const body = new Node('tbody');
  const read = async (path) => {
    if (reports[path]) return { loaded: true, denied: false, result: reports[path] };
    const metric = new URLSearchParams(path.split('?')[1] ?? '').get('metric');
    return { loaded: Boolean(metric), denied: false, result: historyByMetric[metric] ?? [] };
  };
  const context = {
    document: { getElementById: (id) => (id === 'rows' ? body : null), createElement: () => new Row('tr') },
    AbortSignal: { timeout: () => undefined },
    location: { hash: '' },
    setTimeout: () => undefined,
    URLSearchParams,
    WorkbenchConnection: {
      timeoutFor: () => 1000,
      settle: (request) => request(),
      keepTrying: (attempt) => attempt(),
    },
  };
  context.fetch = read;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('workbench/static/okr.js', 'utf8'), context);
  await flushPromises();
  return (ticket) => body.children.find((row) => row.id === `okr-${ticket}`);
}

function loadDashboard(entries, { search = '', readHistory = async () => ({ loaded: true, result: [] }), collector } = {}) {
  const ids = ['dash-categories', 'dash-collector', 'dash-status', 'dash-retry', 'graph-bar', 'graph-compare', 'graph-grouping', 'graph-from', 'graph-to', 'graph-range', 'graph-note', 'graph-title', 'graph-key', 'graph-chart'];
  const byId = Object.fromEntries(ids.map((id) => [id, new Node('div')]));
  const document = {
    getElementById: (id) => byId[id],
    querySelectorAll: () => [],
    createElement: (tag) => new Node(tag),
    createElementNS: (namespace, tag) => new Node(tag),
  };
  const addresses = [];
  const context = {
    document,
    AbortSignal: { timeout: () => undefined },
    fetch: async () => ({}),
    location: { search },
    addEventListener: () => undefined,
    matchMedia: () => ({ matches: false }),
    history: { replaceState: (state, title, address) => addresses.push(address) },
    URLSearchParams,
    console,
    WorkbenchConnection: {
      timeoutFor: () => 1000,
      readWorkbench: async (path) => (path === '/okr/summary' ? { loaded: true, result: { okrs: entries, collector } } : readHistory(path)),
    },
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('workbench/static/okr_graph.js', 'utf8'), context);
  vm.runInContext(fs.readFileSync('workbench/static/okr_dashboard.js', 'utf8'), context);
  const host = byId['dash-categories'];
  const cards = () => host.children.flatMap((category) => category.children[1].children);
  const card = (title) => cards().find((tile) => tile.children[0].textContent === title);
  const selected = () => cards().map((tile) => tile.children[0]).filter((name) => name.attrs['aria-pressed'] === 'true').map((name) => name.textContent);
  return { host, byId, card, selected, addresses };
}

module.exports = { loadDashboard, loadOkrPage };
