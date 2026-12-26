const fs = require('node:fs');
const vm = require('node:vm');
const { Node, flushPromises } = require('./dom_stub.js');

class Row extends Node {
  set innerHTML(html) {
    this.html = html;
    this.children = [new Node('td'), new Node('td'), new Node('td')];
  }
}

async function loadOkrPage(historyByMetric) {
  const body = new Node('tbody');
  const read = async (path) => {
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

module.exports = { loadOkrPage };
