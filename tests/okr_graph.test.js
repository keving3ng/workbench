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
  assert.ok(Math.abs(line.start.y - 1) < 1e-9 && Math.abs(line.end.y - 5) < 1e-9);
  const host = new Node('div');
  const warm = { name: 'warm', shortName: 'warm', slot: 0, points: five, previous: null, target: 3, trend: line, label: (value) => `${value} s` };
  const cold = { name: 'cold', shortName: 'cold', slot: 1, points: five.slice(0, 2), previous: null, target: 4, trend: null, label: (value) => `${value} s` };
  graph.drawChart(host, { span, previousSpan: null, parts: [warm, cold], valueTitle: 'Seconds', smallestStep: 0 });
  const svg = host.children[0];
  const dots = (part) => svg.children.filter((node) => node.attrs.class === `dot ${part}`);
  assert.equal(dots('part-0').length, 5);
  assert.equal(dots('part-1').length, 2);
  assert.ok(svg.children.some((node) => node.attrs.class === 'target part-1'));
  const drawnTrend = svg.children.find((node) => node.attrs.class === 'trend part-0');
  assert.equal(drawnTrend.attrs.x2, dots('part-0')[4].attrs.cx);
  const labels = () => host.children[0].children.filter((node) => node.attrs.class.startsWith('target-label'));
  assert.deepEqual(labels().map((node) => `${node.textContent} ${node.attrs.class}`), [
    'cold target 4 s target-label part-1', 'warm target 3 s target-label part-0',
  ]);
  graph.drawChart(host, { span, previousSpan: null, parts: [{ ...warm, target: 4 }, cold], valueTitle: 'Seconds', smallestStep: 0 });
  assert.ok(Math.abs(labels()[0].attrs.y - labels()[1].attrs.y) >= 14, 'BENCH-327: equal targets keep readable labels');
});

test('a chart keeps week dots and trendline ends inside the plot', () => {
  const graph = loadGraph();
  const span = { from: '2026-12-17', to: '2026-12-23' };
  const host = new Node('div');
  const points = [{ day: '2026-12-14', value: 40, source: 'x' }, { day: '2026-12-21', value: 60, source: 'y' }];
  const part = { name: 'x', shortName: '', slot: 0, points, previous: null, target: null, trend: { start: { x: 0, y: 500 }, end: { x: 6, y: 900 } }, label: (v) => `${v}` };
  graph.drawChart(host, { span, previousSpan: null, parts: [part], valueTitle: 'Percent', smallestStep: 0 });
  const svg = host.children[0];
  const dot = svg.children.find((node) => node.attrs.class === 'dot part-0');
  assert.ok(Number(dot.attrs.cx) >= 28 && Number(dot.attrs.cx) <= 612);
  const trend = svg.children.find((node) => node.attrs.class === 'trend part-0');
  for (const edge of [trend.attrs.y1, trend.attrs.y2]) assert.ok(Number(edge) >= 0 && Number(edge) <= 250);
  const shown = (kind) => svg.children.filter((node) => node.attrs.class.startsWith(kind)).map((node) => node.textContent);
  assert.deepEqual(shown('tick value-tick'), ['0', '200', '400', '600', '800', '1000']);
  assert.deepEqual(shown('tick date-tick'), ['Dec 17', 'Dec 19', 'Dec 20', 'Dec 22', 'Dec 23']);
  graph.drawChart(host, { span: { from: '2026-12-07', to: '2027-01-05' }, previousSpan: null, parts: [part], valueTitle: 'Percent', smallestStep: 0 });
  const acrossYears = host.children[0].children.filter((node) => node.attrs.class.startsWith('tick date-tick'));
  assert.equal(acrossYears[0].textContent, 'Dec 7, 2026');
  const edges = acrossYears.map((node) => node.attrs.x);
  assert.ok(edges.slice(1).every((x, index) => x - edges[index] > 'Dec 7, 2026'.length * 7));
  assert.deepEqual(shown('axis-title'), ['Percent', 'Date']);
});

test('test_bench_321 value ticks are round and cover flat, zero, small and negative values', () => {
  const { valueTicks } = loadGraph();
  const cases = [
    [[100, 100], [0, 20, 40, 60, 80, 100]],
    [[0, 0], [0, 0.2, 0.4, 0.6, 0.8, 1]],
    [[97.7, 100], [97.5, 98, 98.5, 99, 99.5, 100]],
    [[1.3, 2.5], [1, 1.5, 2, 2.5]],
    [[0.04, 0.05], [0.04, 0.042, 0.044, 0.046, 0.048, 0.05]],
    [[-40, 396], [-100, 0, 100, 200, 300, 400]],
  ];
  for (const [values, ticks] of cases) assert.deepEqual(plain(valueTicks(values, 0)), ticks);
  assert.deepEqual(plain(valueTicks([0, 1], 1)), [0, 1]);
});

