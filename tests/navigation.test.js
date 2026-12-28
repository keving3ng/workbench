'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const navigation = require('../workbench/static/navigation.js');

test('parses direct project, section, filter, and resource links', () => {
  const state = navigation.parse('https://workbench.example.test/?view=documents&project=vivi&document_status=changes_requested#DOC-7A%20B');
  assert.deepEqual(state, {
    view: 'documents', project: 'vivi', status: 'active', sort: null, taskSort: '', taskDirection: '', milestone: '', workType: '', query: '',
    documentStatus: 'changes_requested', documentRevision: null, resource: 'DOC-7A B'
  });
});

test('round trips task-list state and keeps deep links encoded', () => {
  const state = {
    view: 'tasks', project: 'workbench', status: 'review', sort: 'name', taskSort: '', taskDirection: '', milestone: 'bench-M2', workType: 'proposal',
    query: 'browser history', documentStatus: 'in_review', documentRevision: null, resource: 'BENCH-19'
  };
  const url = navigation.build(state, '/');
  assert.equal(url, '/?project=workbench&status=review&sort=name&milestone=bench-M2&work_type=proposal&q=browser+history#BENCH-19');
  assert.deepEqual(navigation.parse(url), state);
});

test('old backlog bookmarks open the needs_spec list', () => {
  const opened = { backlog: 'needs_spec', needs_spec: 'needs_spec', attention: 'review', bogus: 'active' };
  for (const [status, list] of Object.entries(opened)) assert.equal(navigation.parse(`/?status=${status}`).status, list);
});

test('BENCH-264, BENCH-298: a mistyped project or link filter is dropped and named, and every server work type is kept', () => {
  const source = require('node:fs').readFileSync(`${__dirname}/../workbench/work_types.py`, 'utf8');
  for (const [, type] of source.matchAll(/'(\w+)'/g)) assert.equal(navigation.parse(`/?work_type=${type}`).workType, type);
  const { milestone, workType, droppedFilters } = navigation.parse('/?milestone=bogus&work_type=zzz');
  assert.deepEqual([milestone, workType, navigation.homeTab('/?work_type=zzz', 'navigate', 'stats')], ['', '', 'tasks']);
  assert.equal(navigation.parse('/?view=documents&milestone=bogus').droppedFilters, undefined);
  assert.match(navigation.droppedNote(droppedFilters), /milestone called “bogus”.*work type called “zzz”/);
  const known = [{ id: 'app' }];
  for (const [project, status, projects, expected] of [
    ['nosuch', 404, known, true], ['app', 404, known, false], ['nosuch', 500, known, false], ['nosuch', 404, [], false], [null, 404, known, false]
  ]) assert.equal(navigation.unknownProject(project, { status }, projects), expected, `${project} ${status}`);
});

test('restores a selected document revision from a copied URL', () => {
  const state = navigation.parse('/?view=documents&revision=3#DOC-ABC123');
  assert.equal(state.documentRevision, 3);
  assert.equal(navigation.build(state), '/?view=documents&revision=3#DOC-ABC123');
});

test('review queue preserves kind filter, project, position, and selected item', () => {
  const state = { view: 'reviews', project: 'app', reviewFilter: 'documents', reviewIndex: 2, reviewKey: 'TASK-3', resource: '' };
  const url = navigation.build(state);
  assert.equal(url, '/?view=reviews&project=app&review_filter=documents&review_index=2&review_item=TASK-3');
  assert.deepEqual(navigation.parse(url), {
    view: 'reviews', project: 'app', status: 'active', sort: null, taskSort: '', taskDirection: '', milestone: '', workType: '', query: '',
    documentStatus: 'in_review', documentRevision: null, reviewFilter: 'documents', reviewIndex: 2, reviewKey: 'TASK-3', resource: ''
  });
});

test('keeps existing audit and milestone fragment links compatible', () => {
  assert.equal(navigation.parse('/?view=audit#BENCH-19').view, 'audit');
  assert.equal(navigation.parse('/#BENCH-M12').resource, 'BENCH-M12');
  assert.equal(navigation.parse('/#/dashboard').resource, '', 'BENCH-165: #/dashboard opened a "Task not found" message');
  assert.equal(navigation.parse('/?view=unknown&status=unknown#%E0%A4%A').view, 'tasks');
});

test('uses push entries for navigation and replace entries for in-place refinements', () => {
  const calls = [];
  const history = { pushState: (...args) => calls.push(['push', ...args]), replaceState: (...args) => calls.push(['replace', ...args]) };
  const state = { view: 'tasks', status: 'review', resource: 'BENCH-19' };
  navigation.commit(history, state, 'push', '/');
  navigation.commit(history, { ...state, resource: '' }, 'replace', '/');
  assert.deepEqual(calls, [
    ['push', { workbenchResource: true }, '', '/?status=review#BENCH-19'],
    ['replace', { workbenchResource: false }, '', '/?status=review']
  ]);
});

test('audit event filter survives reload/history URLs and rejects unknown values', () => {
  const url=navigation.build({view:'audit',project:'bench',auditType:'completed',resource:''});
  assert.equal(url,'/?view=audit&project=bench&audit_type=completed');
  assert.deepEqual([navigation.parse(url).auditType, navigation.parse(url).project], ['completed', 'bench']);
  assert.equal(navigation.parse('/?view=audit&audit_type=invalid').auditType,'');
  assert.equal(navigation.build({view:'audit',auditType:''}),'/?view=audit');
});

test('BENCH-45: project sort options parse and build correctly', () => {
  for (const sortMode of ['name', 'name_desc', 'active', 'created']) {
    const url = navigation.build({ view: 'tasks', sort: sortMode });
    assert.equal(url, `/?sort=${sortMode}`);
    assert.equal(navigation.parse(url).sort, sortMode);
  }
  assert.equal(navigation.build({ view: 'tasks', sort: 'updated' }), '/');
  assert.equal(navigation.parse('/?sort=updated').sort, 'updated');
  assert.equal(navigation.parse('/?sort=unknown').sort, null);
});

test('schedules, stats and tokens views parse and build with optional project scope', () => {
  for (const view of ['schedules', 'stats', 'tokens']) {
    const parsed = navigation.parse(`http://workbench.local/?view=${view}&project=bench`);
    assert.equal(parsed.view, view);
    assert.equal(parsed.project, 'bench');
    assert.equal(navigation.build({ view, project: 'bench', status: 'active' }), `/?view=${view}&project=bench`);
    assert.equal(navigation.build({ view, project: '', status: 'active' }), `/?view=${view}`);
  }
});

test('BENCH-162: only a fresh load of a status-filtered task link opens at the list', () => {
  for (const [url, type, expected] of [
    ['/?status=blocked', 'navigate', true],
    ['/?project=workbench&status=ready', undefined, true],
    ['/', 'navigate', false],
    ['/?project=workbench', 'navigate', false],
    ['/?status=blocked', 'back_forward', false],
    ['/?status=blocked', 'reload', false],
    ['/?status=blocked#BENCH-1', 'navigate', false],
    ['/?view=documents&status=blocked', 'navigate', false],
  ]) assert.equal(navigation.opensAtList(url, type), expected, `${url} ${type}`);
});

test('bench 199 homepage tab survives a reload and status links open Tasks', () => {
  for (const [url, type, stored, expected] of [
    ['/', 'navigate', null, 'stats'],
    ['/', 'reload', 'tasks', 'tasks'],
    ['/', 'reload', 'stats', 'stats'],
    ['/', 'navigate', 'bogus', 'stats'],
    ['/?status=blocked', 'navigate', 'stats', 'tasks'],
    ['/?status=blocked', 'reload', 'stats', 'stats']
  ]) assert.equal(navigation.homeTab(url, type, stored), expected, `${url} ${type} ${stored}`);
});

test('bench 200 project pages open on Tasks and keep their own Stats choice', () => {
  const choices = { app: 'stats', ops: 'bogus' };
  for (const [project, home, expected] of [
    [null, 'stats', 'stats'],
    [null, 'tasks', 'tasks'],
    ['new', 'stats', 'tasks'],
    ['ops', 'stats', 'tasks'],
    ['app', 'tasks', 'stats']
  ]) assert.equal(navigation.pageTab(project, home, choices), expected, `${project} ${home}`);
  const html = require('../workbench/static/dashboard.js').render({ project_id: 'a&b', wip: { counts: { ready: 1 } } }, id => id);
  assert.match(html, /href="\/\?project=a%26b&amp;status=ready" data-state="ready"/);
});

test('BENCH-245: milestone pages keep old links and encode tab, ticket filters and an open ticket', () => {
  const legacy = navigation.parse('/?view=milestones#I-M3');
  assert.deepEqual([legacy.milestonePage, legacy.milestoneTab, legacy.resource], ['I-M3', 'overview', 'I-M3']);
  const filters = { query: 'cache', project: 'jem', state: 'blocked' };
  const page = { view: 'milestones', query: 'offline', resource: 'I-M3', milestonePage: 'I-M3', milestoneTab: 'tickets', ticketFilters: filters };
  const url = navigation.build(page);
  assert.equal(url, '/?view=milestones&q=offline&milestone_tab=tickets&ticket_q=cache&ticket_project=jem&ticket_state=blocked#I-M3');
  assert.deepEqual(navigation.parse(url).ticketFilters, filters);
  const ticket = navigation.parse(navigation.build({ ...page, resource: 'JEM-4' }));
  assert.deepEqual([ticket.resource, ticket.milestonePage, ticket.ticketFilters], ['JEM-4', 'I-M3', filters]);
  assert.equal(navigation.build({ ...page, resource: '', milestoneTab: 'analytics' }), '/?view=milestones&q=offline&milestone_tab=analytics#I-M3');
  assert.equal(navigation.parse('/?view=milestones&milestone_tab=bogus&ticket_q=x#I-M3').milestoneTab, 'overview');
  assert.equal(navigation.parse('/?view=milestones#JEM-4').milestonePage, undefined);
  const chain = { ...page, milestoneTab: 'dependencies', dependencyFocus: 'KEG-1', dependencyFrom: 'tickets' };
  const chainUrl = navigation.build(chain);
  assert.equal(chainUrl, '/?view=milestones&q=offline&milestone_tab=dependencies&dep_focus=KEG-1&dep_from=tickets&ticket_q=cache&ticket_project=jem&ticket_state=blocked#I-M3');
  const parsed = navigation.parse(chainUrl);
  assert.deepEqual([parsed.dependencyFocus, parsed.dependencyFrom, parsed.ticketFilters], ['KEG-1', 'tickets', filters]);
  assert.equal(navigation.build({ ...chain, dependencyFrom: '' }), '/?view=milestones&q=offline&milestone_tab=dependencies&dep_focus=KEG-1#I-M3');
});

test('BENCH-242: milestone list filters survive the URL, the milestone page and Back', () => {
  const listFilters = { scope: 'workspace', lifecycle: 'active', attention: 'you' };
  const list = { view: 'milestones', query: 'tests', milestoneListFilters: listFilters };
  const url = navigation.build(list);
  assert.equal(url, '/?view=milestones&q=tests&milestone_scope=workspace&milestone_lifecycle=active&milestone_attention=you');
  assert.deepEqual(navigation.parse(url).milestoneListFilters, listFilters);
  const page = navigation.parse(navigation.build({ ...list, resource: 'I-M3', milestonePage: 'I-M3' }));
  assert.deepEqual([page.milestonePage, page.milestoneListFilters], ['I-M3', listFilters]);
  const bogus = navigation.parse('/?view=milestones&milestone_scope=x&milestone_lifecycle=y&milestone_attention=z');
  assert.deepEqual(bogus.milestoneListFilters, { scope: '', lifecycle: '', attention: '' });
  assert.equal(navigation.parse('/?milestone_scope=workspace').milestoneListFilters, undefined);
});

test('Lowercase milestone link regression: #app-m1 opens the APP-M1 milestone page', () => {
  const route = navigation.parse('/?view=milestones#app-m1');
  assert.deepEqual([route.milestonePage, navigation.isMilestone(route.resource)], ['APP-M1', true]);
});
