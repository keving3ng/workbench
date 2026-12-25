'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const page = require('../workbench/static/milestonepage.js');
const dependencyTree = require('../workbench/static/dependencytree.js');

class Node {
  constructor(tag) {
    this.tagName = tag;
    this.textContent = '';
    this.children = [];
    this.dataset = {};
    this.attributes = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attributes[name] = value; }
}
const doc = { createElement: tag => new Node(tag) };
const text = node => (typeof node === 'string' ? node : node.textContent + node.children.map(text).join(' '));

const tasks = [
  { id: 'JEM-1', project_id: 'jem', title: 'Cache menu', status: 'ready', priority: 2, claim_owner: null, blocked_by: [] },
  { id: 'JEM-2', project_id: 'jem', title: 'Sync orders', status: 'blocked', priority: 0, blocker: { reason: 'Waiting on payment sandbox' } },
  { id: 'KEG-1', project_id: 'keg', title: 'Open port', status: 'needs_spec', priority: 1, depends_on: ['JEM-1'], blocked_by: ['JEM-1'], claim_owner: 'codex' },
  { id: 'JEM-3', project_id: 'jem', title: 'Old cache', status: 'done', priority: 0 },
  { id: 'JEM-4', project_id: 'jem', title: 'Retry cache', status: 'ready', priority: 0, claim_owner: 'claude' }
];
const summary = {
  member_states: {
    'JEM-1': { state: 'executable' }, 'JEM-2': { state: 'blocked' }, 'KEG-1': { state: 'waiting_on_dependencies' }, 'JEM-4': { state: 'executable' }
  }
};

test('BENCH-245: tickets filter by search, project and state and group by what happens next, most urgent first', () => {
  const cases = [
    [{}, [['executable', 'JEM-4', 'JEM-1'], ['blocked', 'JEM-2'], ['waiting_on_dependencies', 'KEG-1'], ['done', 'JEM-3']]],
    [{ state: 'open', project: 'jem' }, [['executable', 'JEM-4', 'JEM-1'], ['blocked', 'JEM-2']]],
    [{ query: 'cache' }, [['executable', 'JEM-4', 'JEM-1'], ['done', 'JEM-3']]],
    [{ query: 'sandbox' }, [['blocked', 'JEM-2']]],
    [{ query: 'codex' }, [['waiting_on_dependencies', 'KEG-1']]],
    [{ state: 'waiting_on_dependencies' }, [['waiting_on_dependencies', 'KEG-1']]]
  ];
  for (const [filters, expected] of cases) {
    const groups = page.groupTickets(tasks, filters, summary).map(group => [group.key, ...group.tasks.map(task => task.id)]);
    assert.deepEqual(groups, expected, JSON.stringify(filters));
  }
  assert.deepEqual(tasks.map(page.blockerReason), ['', 'Waiting on payment sandbox', 'Waits on JEM-1', '', '']);
});

test('BENCH-245, BENCH-292: tabs work without an add-on, fall back when one fails and come to the top of a phone screen when chosen', () => {
  const milestone = { id: 'I-M3', title: 'Offline', status: 'active', projects: [], tasks, summary: { ...summary, states: { blocked: 1 }, done: 1, counted: 5 } };
  const hooks = {
    href: id => '#' + id, tabHref: tab => '?' + tab, listHref: '/', lifecycle: { active: 'Active' }, statusNames: {}, summaryLines: () => ['1/5 done'],
    dependencyTree, focusHref: (id, from) => `?focus=${id}&from=${from}`, unfocusHref: '?dependencies'
  };
  const panel = tab => page.render(doc, milestone, { tab, filters: {} }, hooks).children[2];
  assert.match(text(panel('dependencies')), /KEG-1 · Open port.*Needs JEM-1/);
  const focused = page.render(doc, milestone, { tab: 'dependencies', filters: {}, focus: 'KEG-1', focusFrom: 'tickets' }, hooks).children[2];
  const blockerRows = focused.children.filter(node => node.tagName === 'ul').flatMap(list => list.children.map(row => row.dataset.taskId));
  assert.deepEqual([focused.children[0].href, blockerRows], ['?dependencies', ['JEM-1']]);
  const held = page.render(doc, milestone, { tab: 'dependencies', filters: {}, focus: 'JEM-1', focusFrom: 'tickets' }, hooks).children[2];
  const links = node => [...(node.className === 'dependency-focus-link' ? [node.href] : []), ...(node.children || []).flatMap(links)];
  assert.deepEqual(links(held), ['?focus=KEG-1&from=tickets']);
  assert.match(text(panel('analytics')), /Blocked 1.*Done 1 of 5/);
  page.registerTab('analytics', () => { throw new Error('analytics offline'); });
  assert.match(text(panel('analytics')), /could not load \(analytics offline\).*Blocked 1/);
  page.registerTab('analytics', target => target.append('Burn-up chart'));
  assert.equal(text(panel('analytics')), 'Burn-up chart');
  for (const [matches, expected] of [[true, ['tickets', 'start milestone-tab-tickets', 'analytics', 'start milestone-tab-analytics']], [false, ['tickets', 'analytics']]]) {
    const seen = [];
    const getElementById = id => ({ scrollIntoView: ({ block }) => seen.push(`${block} ${id}`) });
    const screen = { ...doc, getElementById, defaultView: { matchMedia: () => ({ matches }) } };
    const strip = page.render(screen, milestone, { tab: 'overview', filters: {} }, { ...hooks, selectTab: key => seen.push(key) }).children[1];
    strip.children[1].onclick({ preventDefault() {} });
    strip.onkeydown({ key: 'End', preventDefault() {} });
    assert.deepEqual(seen, expected);
  }
});

const pageHooks = {
  href: id => '#' + id, tabHref: tab => '?' + tab, listHref: '/', lifecycle: {}, statusNames: {}, summaryLines: () => [''],
  dependencyTree, focusHref: id => '?focus=' + id
};
const nextStepText = milestone => text(page.render(doc, milestone, { tab: 'overview', filters: {} }, pageHooks).children[0].children[6]);

test('BENCH-245 regression: an empty open milestone asks for a first ticket instead of reading as finished', () => {
  const cases = [
    [{ status: 'planned', tasks: [], summary: { open: 0 } }, /Add a first ticket/],
    [{ status: 'active', tasks: [tasks[3]], summary: { open: 0 } }, /Nothing left to do here/],
    [{ status: 'done', tasks: [], summary: { open: 0 } }, /Nothing left to do here/],
    [{ status: 'active', tasks: [tasks[1]], summary: { open: 1 } }, /Nothing you can act on yet/]
  ];
  for (const [fields, expected] of cases) {
    assert.match(nextStepText({ id: 'I-M4', title: 'Empty', projects: [], ...fields }), expected, JSON.stringify(fields));
  }
});

test('BENCH-245 regression: Dependencies lists a parent that waits on its own open tickets', () => {
  const family = [
    { id: 'APP-2', title: 'Feedback inbox', status: 'ready', priority: 2, depends_on: [], blocked_by: [] },
    { id: 'APP-3', title: 'Store rows', status: 'ready', priority: 2, parent_id: 'APP-2', depends_on: [], blocked_by: [] },
    { id: 'APP-4', title: 'List view', status: 'done', priority: 2, parent_id: 'APP-2', depends_on: [], blocked_by: [] },
    { id: 'APP-5', title: 'Old parent', status: 'ready', priority: 2, depends_on: [], blocked_by: [] },
    { id: 'APP-6', title: 'Finished child', status: 'done', priority: 2, parent_id: 'APP-5', depends_on: [], blocked_by: [] }
  ];
  const milestone = { id: 'I-M5', title: 'Family', status: 'active', projects: [], tasks: family, summary: {} };
  const panel = page.render(doc, milestone, { tab: 'dependencies', filters: {} }, pageHooks).children[2];
  const waiting = panel.children.find(node => (node.className || '').includes('dependency-waiting'));
  const rows = waiting.children.map(row => row.dataset.taskId);
  assert.deepEqual(rows, ['APP-2']);
  assert.match(text(panel), /APP-2 · Feedback inbox.*Waits on its own tickets: APP-3/);
});

const headerOf = milestone => page.render(doc, milestone, { tab: 'overview', filters: {} }, pageHooks).children[0];
const analyticsOf = milestone => text(page.render(doc, milestone, { tab: 'analytics', filters: {} }, pageHooks).children[2]);

test('BENCH-269 regression: missing or partial counts on the milestone page never read as zero', () => {
  page.registerTab('analytics', undefined);
  const unknown = { id: 'I-M6', title: 'Unknown', status: 'active', projects: [], tasks, summary: null };
  const header = headerOf(unknown);
  assert.equal(header.children.some(child => child.tagName === 'progress'), false);
  assert.match(text(header), /Counts unavailable/);
  assert.match(analyticsOf(unknown), /Counts unavailable/);
  assert.doesNotMatch(analyticsOf(unknown), /Done 0 of 0|Blocked 0/);
  const partial = { ...unknown, summary: { states: { blocked: 1 }, done: 1, counted: 5, percent: 20, partial: true, missing: ['OPS-9'] } };
  assert.match(text(headerOf(partial)), /Some counts are missing: OPS-9/);
  assert.match(analyticsOf(partial), /Blocked 1.*Done 1 of 5.*Some counts are missing: OPS-9/);
});

test('BENCH-269 regression: a next action owned by Kevin reads as for you', () => {
  const step = { action: 'decide', id: 'JEM-2', title: 'Pick a sandbox', urgency: 0, owner: 'kevin' };
  const milestone = { id: 'I-M7', title: 'Owner', status: 'active', projects: [], tasks, summary: { open: 1, next_action: step } };
  assert.match(text(headerOf(milestone)), /for you/);
  assert.doesNotMatch(text(headerOf(milestone)), /for kevin/);
});

test('BENCH-246: Dependencies names the other milestone of a downstream ticket and gives it no chain link', () => {
  const own = [{ id: 'APP-1', title: 'Store rows', status: 'ready', priority: 2, depends_on: [], blocked_by: [] }];
  const downstream = { successors: { 'APP-1': ['OPS-7'] }, downstream_outside: [{ id: 'OPS-7', milestone_id: 'I-M9', project_id: 'ops', status: 'ready' }] };
  const rows = { member_states: { 'APP-1': { state: 'executable' } }, ...downstream };
  const milestone = { id: 'I-M5', title: 'Rows', status: 'active', projects: [], tasks: own, summary: rows };
  const panel = page.render(doc, milestone, { tab: 'dependencies', filters: {} }, pageHooks).children[2];
  assert.match(text(panel), /holds up 0 tickets · 1 in other milestones.*OPS-7.*Title not available.*In I-M9 · not counted in progress/);
  const focusTargets = node => [...(node.className === 'dependency-focus-link' ? [node.href] : []), ...(node.children || []).flatMap(focusTargets)];
  assert.deepEqual([...new Set(focusTargets(panel))], ['?focus=APP-1']);
});

test('Resolution waiter regression: Dependencies lists a blocked ticket that waits on the open ticket its blocker names', () => {
  const pair = [
    { id: 'APP-1', title: 'Fix login', status: 'ready', priority: 2, depends_on: [], blocked_by: [] },
    { id: 'APP-2', title: 'Ship app', status: 'blocked', priority: 2, depends_on: [], blocked_by: [], blocker: { resolution: { task_id: 'APP-1' } } }
  ];
  const milestone = { id: 'I-M6', title: 'Pair', status: 'active', projects: [], tasks: pair, summary: {} };
  const panel = page.render(doc, milestone, { tab: 'dependencies', filters: {} }, pageHooks).children[2];
  const waiting = panel.children.find(node => (node.className || '').includes('dependency-waiting'));
  assert.deepEqual(waiting?.children.map(row => row.dataset.taskId), ['APP-2']);
  assert.match(text(panel), /APP-2 · Ship app.*APP-1/);
});
