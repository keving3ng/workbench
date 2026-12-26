const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, flushPromises } = require('./dom_stub.js');
const { loadOkrPage } = require('./okr_page_stub.js');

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
  const { host, byId } = loadDashboard(entries, { collector: { last_error: 'HTTPError 502', stalled: false } });
  await flushPromises();
  assert.equal(byId['dash-collector'].textContent, 'Collection is failing (HTTPError 502). No data yet.');
  const byName = Object.fromEntries(host.children.map((node) => [node.children[0].textContent, node]));
  assert.equal(byName['Calm · 1 OKRs · nothing off target'].open, false);
  assert.equal(byName['Busy · 1 OKRs · 1 off target'].open, true);
  const texts = byName['X · 1 OKRs · nothing off target'].children[1].children[0].children.map((node) => node.textContent);
  assert.ok(texts.includes('No value yet') && texts.includes('no recording'));
});

const okr = (title, fields = {}) => ({
  title, metric: title.toLowerCase(), category: 'Runners', unit: 's', target: 60, direction: 'lower', value: 10, trend: null, age_hours: 1, ...fields,
});

test('test_bench_319 clicking a card shows it in the one graph, marks it and keeps it in the address', async () => {
  const entries = [okr('Slow', { value: 200 }), okr('Fast'), okr('Unkept', { metric: null }), okr('Unrecorded', { value: null })];
  const twoMonthsAgo = new Date(Date.now() - 60 * 86400000).toISOString().slice(0, 10);
  const readHistory = async () => ({ loaded: true, result: [{ day: twoMonthsAgo, value: 5, recorded_at: 0 }] });
  const page = loadDashboard(entries, { search: '?days=7&grouping=week', readHistory });
  await flushPromises();
  assert.deepEqual(page.selected(), ['Slow']);
  page.card('Fast').children[0].click();
  assert.deepEqual(page.selected(), ['Fast']);
  assert.equal(page.byId['graph-title'].textContent, 'Fast');
  assert.equal(page.addresses.at(-1), '?days=7&grouping=week&okr=fast');
  for (const title of ['Unkept', 'Unrecorded']) assert.equal(page.card(title).children[0].listeners.click, undefined);
  await flushPromises();
  assert.equal(page.byId['graph-chart'].children.length, 0);
  page.byId['graph-bar'].children.find((button) => button.textContent === '90 days').click();
  assert.equal(page.byId['graph-chart'].children[0].tagName, 'svg');
  const shared = loadDashboard([...entries, okr('Calm', { category: 'Folded' })], { search: '?okr=calm' });
  await flushPromises();
  assert.deepEqual(shared.selected(), ['Calm']);
  assert.equal(shared.host.children[1].open, true);
});

test('test_bench_327 a graph with two series can show either one, in its own color and scale', async () => {
  const entries = [['Pickup, p95 warm', 's'], ['Pickup, p95 cold', 's'], ['Pickup jobs', 'count']]
    .map(([title, unit]) => okr(title, { ticket: 'BENCH-207', unit }));
  const day = new Date(Date.now() - 2 * 86400000).toISOString().slice(0, 10);
  const readHistory = async (path) => ({ loaded: true, result: [{ day, value: path.endsWith('warm') ? 396 : 40, recorded_at: 0 }] });
  const page = loadDashboard(entries, { search: '?days=7&series=pickup%2C%20p95%20cold', readHistory });
  await flushPromises();
  const drawn = (kind) => page.byId['graph-chart'].children[0].children.filter((node) => node.attrs.class.startsWith(kind));
  const dots = () => drawn('dot').map((node) => node.attrs.class);
  const titleAndTop = () => [page.byId['graph-title'].textContent, drawn('tick value-tick').at(-1).textContent];
  const buttons = () => page.byId['graph-key'].children;
  const show = (text) => buttons().find((button) => button.textContent === text).click();
  const pressed = () => buttons().filter((button) => button.attrs['aria-pressed'] === 'true').map((button) => button.textContent);
  assert.deepEqual([dots(), titleAndTop(), page.selected(), pressed()], [['dot part-1'], ['Pickup, p95 cold', '60'], ['Pickup, p95 cold'], ['cold']]);
  show('Show all');
  assert.deepEqual([dots(), titleAndTop(), pressed()], [['dot part-0', 'dot part-1'], ['Pickup, p95', '400'], ['Show all']]);
  show('warm');
  assert.deepEqual([dots(), titleAndTop()], [['dot part-0'], ['Pickup, p95 warm', '400']]);
  assert.match(page.addresses.at(-1), /&series=pickup%2C\+p95\+warm$/);
  page.card('Pickup, p95 cold').children[0].click();
  await flushPromises();
  assert.deepEqual([dots(), pressed()], [['dot part-0', 'dot part-1'], ['Show all']]);
  assert.doesNotMatch(page.addresses.at(-1), /series/);
  page.card('Pickup jobs').children[0].click();
  await flushPromises();
  assert.deepEqual([dots(), buttons().length], [['dot part-0'], 0]);
  const unlike = loadDashboard(['Warm start', 'Cold start'].map((name) => okr(name, { ticket: 'X' })), { search: '?okr=cold%20start' });
  await flushPromises();
  assert.equal(unlike.byId['graph-title'].textContent, 'Cold start');
});

test('test_bench_319 a slow earlier graph never replaces the card clicked last', async () => {
  const waiting = {};
  const readHistory = (path) => new Promise((resolve) => { waiting[path.split('=')[1]] = resolve; });
  const page = loadDashboard([okr('First'), okr('Second')], { readHistory });
  await flushPromises();
  page.card('Second').children[0].click();
  waiting.second({ loaded: true, result: [] });
  await flushPromises();
  waiting.first({ loaded: false });
  await flushPromises();
  assert.equal(page.byId['graph-chart'].textContent, 'No recordings in this range.');
});

test('test_bench_319 status light and trend say how each OKR is doing', async () => {
  const cases = [
    [{ value: 60 }, 'green', 'On target · under 60 s'],
    [{ value: 72 }, 'yellow', 'Just off target · under 60 s'],
    [{ value: 73 }, 'red', 'Off target · under 60 s'],
    [{ value: 48, direction: 'higher' }, 'yellow', 'Just off target · at least 60 s'],
    [{ value: 1, target: 0 }, 'red', 'Off target · under 0 s'],
    [{ target: null }, 'none', 'No target yet'],
    [{ value: null }, 'none', 'No value yet'],
    [{ value: null, age_hours: null, fills_in: 'Fills in later' }, 'age', 'Fills in later'],
    [{ live: true, day: '2026-12-05', age_hours: 0 }, 'age', 'worked out live · Dec 5'],
    [{ live: true, weekly: true, day: '2026-12-21' }, 'age', 'worked out live · week of Dec 21'],
    [{ trend: { change: 'up', usual: 5 } }, 'trend worse', '▲ Up from the usual 5 s · worse'],
    [{ trend: { change: 'up', usual: 5 }, direction: 'higher' }, 'trend better', '▲ Up from the usual 5 s · better'],
    [{ trend: { change: 'down', usual: 5 }, direction: null }, 'trend ', '▼ Down from the usual 5 s'],
    [{ trend: { change: 'flat', usual: 5 } }, 'trend ', '→ Steady, usually 5 s'],
  ];
  const page = loadDashboard(cases.map(([fields], index) => okr(`Case ${index}`, fields)));
  await flushPromises();
  cases.forEach(([, className, text], index) => {
    const shown = page.card(`Case ${index}`).children.findLast((node) => node.textContent === text);
    assert.ok(shown.className.endsWith(className), `${text}: ${shown.className}`);
  });
});

test('test_bench_336 the pickup row shows p95 and average per day, named busy and idle', async () => {
  const day = new Date(Date.now() - 2 * 86400000).toISOString().slice(0, 10);
  const sample = (value) => [{ day, value, recorded_at: 0, detail: { jobs: 3, never_started: 1 } }];
  const row = await loadOkrPage({ runner_pickup_seconds_p95_warm: sample(549), runner_pickup_seconds_avg_warm: sample(240), runner_pickup_seconds_p95_cold: sample(700) });
  const lines = row('bench-207').children[1].textContent.split('\n');
  assert.deepEqual([lines[0].split(' ')[0], lines[1], lines[3].split(' ')[0], lines[4]], ['Busy', `${day}: p95 549 s, average 240 s (3 jobs, 1 never started)`, 'Idle', `${day}: p95 700 s, average — (3 jobs, 1 never started)`]);
});
