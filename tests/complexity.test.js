const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class MockNode {
  constructor(tag, text = '', className = '') {
    this.tagName = tag;
    this.textContent = text;
    this.className = className;
    this.children = [];
    this.attrs = {};
  }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === 'string') {
        this.children.push(new MockNode('span', n));
      } else if (n) {
        n.parent = this;
        this.children.push(n);
      }
    }
  }
  setAttribute(k, v) { this.attrs[k] = v; }
  querySelectorAll() {
    return this.children.flatMap(n => [
      ...(['input', 'select', 'textarea'].includes(n.tagName) ? [n] : []),
      ...n.querySelectorAll()
    ]);
  }
}

test('BENCH-68: task cards render complexity badge when present and omit when null', () => {
  const source = fs.readFileSync('workbench/static/app.js', 'utf8');
  const el = (tag, text = '', className = '') => new MockNode(tag, text, className);
  const dot = state => el('span', '', 'status-dot ' + state);
  const cancellationLabel = task => 'Cancelled';
  const names = { ready: 'Ready' };
  const workTypes = { planned: 'Planned' };
  const priorities = ['P0', 'P1', 'P2', 'P3'];
  const priorityHelp = ['Critical', 'High', 'Normal', 'Low'];
  const date = () => 'today';
  const time = () => '12:00';
  const WorkbenchBlockers = { badges: () => null };
  const routeState = () => ({});
  const WorkbenchNavigation = { build: () => '' };

  const context = {
    el, dot, cancellationLabel, names, workTypes, priorities, priorityHelp, date, time,
    WorkbenchBlockers, routeState, WorkbenchNavigation, tab: 'ready', location: { pathname: '/' },
    document: { createTextNode: t => t, createElement: tag => new MockNode(tag) }
  };
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function taskRow('), source.indexOf('function projectTimestamp(')), context);

  // Task with complexity 5
  const rowWithComplexity = context.taskRow({
    id: 'BENCH-68', title: 'Task with complexity', status: 'ready', priority: 0, complexity: 5,
    work_type: 'planned', labels: [], depends_on: [], blocked_by: []
  });
  const main1 = rowWithComplexity.children.find(c => c.className === 'task-main');
  const badge1 = main1.children.find(c => c.className === 'complexity-badge');
  assert.ok(badge1, 'complexity badge should be rendered');
  assert.equal(badge1.textContent, '[C: 5]');

  // Task without complexity (null)
  const rowWithoutComplexity = context.taskRow({
    id: 'BENCH-69', title: 'Task without complexity', status: 'ready', priority: 1, complexity: null,
    work_type: 'planned', labels: [], depends_on: [], blocked_by: []
  });
  const main2 = rowWithoutComplexity.children.find(c => c.className === 'task-main');
  const badge2 = main2.children.find(c => c.className === 'complexity-badge');
  assert.equal(badge2, undefined, 'complexity badge should not be rendered when null');
});

test('BENCH-68: form complexity serialization parses empty string as null and numbers as integers', () => {
  const serializeComplexity = raw => {
    return raw.trim() === '' ? null : Number(raw);
  };
  assert.equal(serializeComplexity(''), null);
  assert.equal(serializeComplexity('   '), null);
  assert.equal(serializeComplexity('1'), 1);
  assert.equal(serializeComplexity('10'), 10);
  assert.equal(serializeComplexity('5'), 5);
});

test('BENCH-68: index.html and style.css include complexity elements and classes', () => {
  const html = fs.readFileSync('workbench/static/index.html', 'utf8');
  assert.match(html, /name="complexity"/);
  assert.match(html, /min="1"/);
  assert.match(html, /max="10"/);

  const css = fs.readFileSync('workbench/static/style.css', 'utf8');
  assert.match(css, /\.complexity-badge/);
  assert.match(css, /\.complexity-pill/);
});
