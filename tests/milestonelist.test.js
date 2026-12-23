'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const list = require('../workbench/static/milestonelist.js');
const summaryText = require('../workbench/static/milestonesummary.js');
const page = require('../workbench/static/milestonepage.js');

class Node {
  constructor(tag) {
    this.tagName = tag;
    this.textContent = '';
    this.children = [];
    this.dataset = {};
    this.attributes = {};
  }
  append(...nodes) {
    this.children.push(...nodes);
  }
  setAttribute(name, value) {
    this.attributes[name] = value;
  }
}
const doc = { createElement: tag => new Node(tag) };
const text = node => (typeof node === 'string' ? node : [node.textContent, ...node.children.map(text)].join(' '));
const all = (node, tag) => (typeof node === 'string' ? [] : [...(node.tagName === tag ? [node] : []), ...node.children.flatMap(child => all(child, tag))]);

const states = (values = {}) => ({ running: 0, executable: 0, waiting_on_dependencies: 0, blocked: 0, awaiting_human: 0, unknown: 0, ...values });
const summary = (values = {}) => ({
  members: 5, done: 1, cancelled: 0, counted: 5, percent: 20, open: 4, states: states({ running: 1, executable: 1, blocked: 1, awaiting_human: 1 }),
  decisions_for_kevin: 1, actions_for_kevin: 0, external_blockers: [], cycles: [], partial: false, missing: [], overlapping: 0, hidden_actions: 0,
  next_action: { id: 'APP-3', title: 'Pick a runner', action: 'decide', owner: 'kevin', urgency: 1, impact: 2 }, ...values
});
const milestones = [
  { id: 'APP-M1', title: 'Launch', status: 'done', project_id: 'app', projects: [{ id: 'app', name: 'App' }], summary: summary({ open: 0, states: states(), decisions_for_kevin: 0, next_action: null }) },
  { id: 'JEM-M1', title: 'Offline sync', status: 'planned', project_id: 'jem', projects: [{ id: 'jem', name: 'Jem' }], summary: summary({ members: 0, counted: 0, done: 0, open: 0, percent: 0, states: states(), decisions_for_kevin: 0, next_action: null }) },
  { id: 'APP-M2', title: 'Billing', status: 'active', project_id: 'app', projects: [{ id: 'app', name: 'App' }], summary: summary({ decisions_for_kevin: 0, next_action: null, states: states({ blocked: 2 }) }) },
  { id: 'I-M1', title: 'Old initiative', status: 'cancelled', project_id: null, projects: [], summary: summary({ open: 0, states: states(), decisions_for_kevin: 0, next_action: null }) },
  { id: 'I-M3', title: 'Test quality', status: 'active', project_id: null, outcome: 'Catch regressions', projects: [{ id: 'jem', name: 'Jem' }, { id: 'keg', name: 'Keg' }], summary: summary() },
  { id: 'I-M4', title: 'Docs', status: 'planned', project_id: null, projects: [], summary: undefined }
];
const ids = items => items.map(m => m.id);
const none = { query: '', scope: '', lifecycle: '', attention: '' };

test('BENCH-242: active workspace initiatives lead, then active project milestones, planned, and finished work in history', () => {
  const cases = [
    [none, '', ['I-M3', 'APP-M2', 'I-M4', 'JEM-M1'], ['APP-M1', 'I-M1']],
    [{ ...none, scope: 'workspace' }, '', ['I-M3', 'I-M4'], ['I-M1']],
    [{ ...none, lifecycle: 'done' }, '', ['APP-M1'], []],
    [{ ...none, attention: 'you' }, '', ['I-M3'], []],
    [{ ...none, attention: 'stuck' }, '', ['APP-M2'], []],
    [{ ...none, attention: 'unclear' }, '', ['I-M4'], []],
    [{ ...none, query: 'keg' }, '', ['I-M3'], []],
    [{ ...none, query: 'regressions' }, '', ['I-M3'], []],
    [{ ...none, query: 'app-m' }, '', ['APP-M2'], ['APP-M1']],
    [none, 'jem', ['I-M3', 'JEM-M1'], []]
  ];
  for (const [filters, project, shown, history] of cases) {
    const arranged = list.arrange(milestones, filters, project);
    assert.deepEqual([ids(arranged.shown), ids(arranged.history)], [shown, history], JSON.stringify(filters) + project);
  }
});

const hooks = {
  summary: summaryText,
  lifecycle: { active: 'Active', planned: 'Planned', done: 'Done' },
  milestoneHref: (id, tab, state) => `/m/${id}/${tab}/${state}`,
  ticketHref: id => '/t/' + id,
  openMilestone: () => {},
  openTicket: () => {}
};
const card = id => list.card(doc, milestones.find(m => m.id === id), hooks);
const hrefs = node => all(node, 'a').map(link => [link.textContent, link.href]);

test('BENCH-242: a card leads with the title, links counts and the next action, and opens in a new tab on modified clicks', () => {
  const active = card('I-M3');
  assert.equal(all(active, 'h2')[0].children[0].href, '/m/I-M3/overview/');
  assert.match(text(active), /Workspace · 2 projects/);
  assert.deepEqual(hrefs(active).slice(1), [
    ['APP-3', '/t/APP-3'], ['1 running', '/m/I-M3/tickets/running'], ['1 can start now', '/m/I-M3/tickets/executable'],
    ['1 blocked', '/m/I-M3/tickets/blocked'], ['1 decision for you', '/m/I-M3/tickets/awaiting_human']
  ]);
  assert.match(text(active), /Decide .*APP-3.* Pick a runner/);
  let opened = '';
  const link = all(active, 'a')[1];
  const plain = { preventDefault: () => { opened = 'prevented'; } };
  link.onclick({ ...plain, metaKey: true, button: 0 });
  assert.equal(opened, '');
  link.onclick({ ...plain, button: 0 });
  assert.equal(opened, 'prevented');
});

test('BENCH-242: missing, empty and partial counts never read as zero progress', () => {
  const cases = [
    ['I-M4', /Counts unavailable/, /0\/0|0%/],
    ['JEM-M1', /No tickets yet.*Add a first ticket/, /0\/0|0%/],
    ['APP-M1', /1\/5 done · 20%.*Nothing left to do/, /Counts unavailable/]
  ];
  for (const [id, shows, hides] of cases) {
    assert.match(text(card(id)), shows, id);
    assert.doesNotMatch(text(card(id)), hides, id);
  }
  assert.equal(all(card('I-M4'), 'progress').length, 0);
  const partial = list.card(doc, { ...milestones[4], summary: summary({ partial: true, missing: ['OPS-9'] }) }, hooks);
  assert.match(text(partial), /Some counts are missing: OPS-9/);
});

test('Needs you filter regression: a milestone whose card says waiting on you matches Needs you', () => {
  const review = { ...milestones[2], id: 'APP-M3', summary: summary({ decisions_for_kevin: 0, states: states({ awaiting_human: 1 }) }) };
  assert.match(text(list.card(doc, review, hooks)), /1 waiting on you/);
  assert.deepEqual(ids(list.arrange([review], { ...none, attention: 'you' }, '').shown), ['APP-M3']);
});

test('Waiting on you undercount regression: a card with a decision also counts a review that has no reason', () => {
  const mixed = { ...milestones[2], id: 'APP-M4', summary: summary({ decisions_for_kevin: 1, states: states({ awaiting_human: 2 }) }) };
  assert.match(text(list.card(doc, mixed, hooks)), /1 decision for you.*1 more waiting on you/);
});

test('BENCH-243: card, page lines and ticket groups show unchecked, stale and refused Bullpen evidence apart from can start', () => {
  const preflight = {
    runner: { status: 'offline', last_check_at: 1798000000 }, counts: { executable: 0, stale: 1, omitted: 1, unsupported: 0, refused: 1 }, more_items: 0,
    items: [
      { id: 'APP-7', verdict: 'refused', cause: 'missing_project', owner: 'kevin', checked_at: 1798000000, reasons: [{ code: 'missing_project', message: '' }] },
      { id: 'APP-8', verdict: 'stale', cause: 'permission', owner: 'bullpen', checked_at: 1798000000, reasons: [] },
      { id: 'APP-9', verdict: 'omitted', cause: 'runner_offline', owner: 'bullpen', checked_at: null, reasons: [] }
    ]
  };
  const checked = summary({ states: states({ blocked: 1, stale_evidence: 1, omitted: 1 }), evidence: { preflight } });
  const node = list.card(doc, { ...milestones[4], summary: checked }, hooks);
  assert.ok(hrefs(node).some(([label, href]) => label === '1 ready, not checked by Bullpen' && href === '/m/I-M3/tickets/omitted'));
  assert.ok(!hrefs(node).some(([label]) => label.includes('can start now')));
  assert.match(text(node), /Bullpen checks offline since/);
  const lines = summaryText.lines(checked, true);
  assert.ok(lines.some(line => /^APP-7 · Bullpen cannot start it · Bullpen does not know this project · for you · checked /.test(line)));
  assert.ok(lines.includes('APP-9 · Not checked · not checked, Bullpen is offline · for bullpen · never checked'));
  assert.ok(lines.some(line => line.startsWith('APP-8 · Check out of date · permissions changed')));
  const rows = [{ id: 'APP-9', project_id: 'app', title: 'New', status: 'ready', priority: 2 }];
  assert.deepEqual(page.groupTickets(rows, {}, { member_states: { 'APP-9': { state: 'omitted' } } }).map(g => g.key), ['omitted']);
});
