const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node } = require('./dom_stub.js');

const plain = (value) => JSON.parse(JSON.stringify(value));

function loadGraph() {
  const document = { createElement: (tag) => new Node(tag), createElementNS: (ns, tag) => new Node(tag) };
  const context = { document, module: { exports: {} } };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('workbench/static/okr_graph.js', 'utf8'), context);
  return context.module.exports;
}

test('windows, medians per week, offsets-based trendline and a chart with one dot per point, target and trend', () => {
  const graph = loadGraph();
  const span = graph.windowEndingOn('2026-12-23', 7);
  assert.deepEqual(plain(span), { from: '2026-12-17', to: '2026-12-23' });
  assert.deepEqual(plain(graph.previousWindowOf(span)), { from: '2026-12-10', to: '2026-12-16' });
  const daily = [
    { day: '2026-12-14', value: 10, source: 'a' },
    { day: '2026-12-15', value: 20, source: 'b' },
    { day: '2026-12-16', value: 90, source: 'c' },
    { day: '2026-12-21', value: 30, source: 'd' },
  ];
  assert.deepEqual(plain(graph.groupPoints(daily, 'week')), [
    { day: '2026-12-14', value: 20, source: 'median of 3 samples' },
    { day: '2026-12-21', value: 30, source: 'median of 1 sample' },
  ]);
  const five = [1, 2, 3, 4, 5].map((value) => ({ day: `2026-12-${16 + value}`, value }));
  assert.equal(graph.trendline(five.slice(0, 4), span), null);
  const line = graph.trendline(five, { from: '2026-12-17', to: '2026-12-23' });
  assert.ok(Math.abs(line.start.y - 1) < 1e-9 && Math.abs(line.end.y - 7) < 1e-9);
  const host = new Node('div');
  const warm = { name: 'warm', points: five, previous: null, target: 3, trend: line, label: (value) => `${value} s` };
  const cold = { name: 'cold', points: five.slice(0, 2), previous: null, target: 4, trend: null, label: (value) => `${value} s` };
  graph.drawChart(host, { span, previousSpan: null, parts: [warm, cold] });
  const svg = host.children[0];
  const dots = (part) => svg.children.filter((node) => node.attrs.class === `dot ${part}`);
  assert.equal(dots('part-0').length, 5);
  assert.equal(dots('part-1').length, 2);
  assert.ok(svg.children.some((node) => node.attrs.class === 'target part-1'));
  assert.ok(svg.children.some((node) => node.attrs.class === 'trend part-0'));
});

test('a chart keeps week dots and trendline ends inside the plot', () => {
  const graph = loadGraph();
  const span = { from: '2026-12-17', to: '2026-12-23' };
  const host = new Node('div');
  const points = [{ day: '2026-12-14', value: 40, source: 'x' }, { day: '2026-12-21', value: 60, source: 'y' }];
  const part = { name: 'x', points, previous: null, target: null, trend: { start: { x: 0, y: 500 }, end: { x: 6, y: 900 } }, label: (v) => `${v}` };
  graph.drawChart(host, { span, previousSpan: null, parts: [part] });
  const svg = host.children[0];
  const dot = svg.children.find((node) => node.attrs.class === 'dot part-0');
  assert.ok(Number(dot.attrs.cx) >= 28 && Number(dot.attrs.cx) <= 612);
  const trend = svg.children.find((node) => node.attrs.class === 'trend part-0');
  for (const edge of [trend.attrs.y1, trend.attrs.y2]) assert.ok(Number(edge) >= 0 && Number(edge) <= 220);
});

