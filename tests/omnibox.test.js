'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function makeStorage(initial = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem(key) { return store.has(key) ? store.get(key) : null; },
    setItem(key, val) { store.set(key, String(val)); },
    removeItem(key) { store.delete(key); },
    clear() { store.clear(); }
  };
}

class MockNode {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.children = [];
    this.attributes = {};
    this.className = '';
    this.textContent = '';
    this.hidden = false;
    this.value = '';
    this.id = '';
    this.type = '';
    this.open = false;
    this.listeners = {};
    this.classList = {
      toggle: (cls, force) => {
        const parts = new Set(this.className.split(/\s+/).filter(Boolean));
        const shouldAdd = force === undefined ? !parts.has(cls) : Boolean(force);
        if (shouldAdd) parts.add(cls); else parts.delete(cls);
        this.className = [...parts].join(' ');
      }
    };
  }
  append(...nodes) {
    for (const n of nodes) if (n !== null && n !== undefined) this.children.push(n);
  }
  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatch(type, event = {}) {
    for (const fn of (this.listeners[type] || [])) fn(event);
  }
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatch('close', {}); }
  focus() {}
  select() {}
  scrollIntoView() {}
}

function loadOmniboxContext(storage = makeStorage()) {
  const source = fs.readFileSync('workbench/static/app.js', 'utf8');
  const nodes = {
    '#workspace': new MockNode('div'),
    '#omnibox-dialog': new MockNode('dialog'),
    '#omnibox-input': new MockNode('input'),
    '#omnibox-status': new MockNode('div'),
    '#omnibox-results': new MockNode('div'),
    '#omnibox-trigger': new MockNode('button')
  };
  const openedTasks = [];
  const openedDocs = [];
  const openedMilestones = [];
  const navigatedViews = [];

  const context = {
    localStorage: storage,
    navigator: { platform: 'MacIntel' },
    document: { activeElement: nodes['#omnibox-trigger'] },
    window: new MockNode('window'),
    URLSearchParams,
    setTimeout: fn => { fn(); return 1; },
    clearTimeout: () => {},
    el: (tag, text, cls) => {
      const n = new MockNode(tag);
      if (text !== undefined) n.textContent = text;
      if (cls) n.className = cls;
      return n;
    },
    $: sel => {
      if (nodes[sel]) return nodes[sel];
      if (sel.startsWith('#omnibox-option-')) {
        const id = sel.slice(1);
        return nodes['#omnibox-results'].children.find(c => c.id === id) || null;
      }
      return null;
    },
    names: { needs_spec: 'Needs spec', ready: 'Ready', in_progress: 'In progress', blocked: 'Blocked', review: 'In review', done: 'Done', cancelled: 'Cancelled' },
    priorities: ['P0', 'P1', 'P2', 'P3'],
    documentStates: { approved: 'Approved', in_review: 'Awaiting review', published: 'Published', draft: 'Draft' },
    milestoneNames: { active: 'Active', planned: 'Planned', done: 'Done', cancelled: 'Cancelled' },
    cancellationResolutions: { wont_do: "Won't do", cancelled: 'Cancelled' },
    cancellationLabel: task => task?.cancellation?.resolution === 'wont_do' ? "Won't do" : 'Cancelled',
    projects: [
      { id: 'bench', name: 'Workbench', description: 'Agent workspace' },
      { id: 'map', name: 'MatchaMap', description: 'Matcha discovery' }
    ],
    tasks: [
      { id: 'BENCH-56', project_id: 'bench', title: 'Add quick status filters to omnibox', status: 'in_progress', priority: 2, labels: ['omnibox', 'ui'] },
      { id: 'BENCH-60', project_id: 'bench', title: 'Urgent production outage fix', status: 'ready', priority: 0, labels: ['ops'] },
      { id: 'MAP-5', project_id: 'map', title: 'Harden security audit', status: 'blocked', priority: 0, labels: ['security'] },
      { id: 'BENCH-49', project_id: 'bench', title: 'Review proposal for schema migration', status: 'review', priority: 1, labels: ['db'] }
    ],
    documents: [
      { id: 'DOC-1', project_id: 'bench', title: 'Omnibox architecture', status: 'published', kind: 'document', revision: 2 }
    ],
    milestones: [
      { id: 'BENCH-M1', project_id: 'bench', title: 'Omnibox v2', status: 'active' }
    ],
    selected: null,
    view: 'tasks',
    milestoneFilter: '',
    tab: 'active',
    taskSort: '',
    taskDirection: '',
    resource: '',
    writeRoute: () => {},
    closeOpenResource: () => {},
    load: async () => {},
    openTask: async id => { openedTasks.push(id); },
    openDocument: async id => { openedDocs.push(id); },
    openMilestone: async id => { openedMilestones.push(id); },
    navigateView: v => { navigatedViews.push(v); },
    api: async () => ({ items: [] }),
    toast: () => {},
    nodes,
    openedTasks,
    openedDocs,
    openedMilestones,
    navigatedViews
  };

  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('let omniboxInvoker='), source.length), context);
  return context;
}

test('BENCH-56: parseOmniboxQuery extracts :status, #p0..#p3, #label, and free-text terms', () => {
  const ctx = loadOmniboxContext();
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.parseOmniboxQuery(':blocked'))), {
    statuses: ['blocked'],
    priorities: [],
    labels: [],
    text: '',
    hasTaskFilters: true
  });
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.parseOmniboxQuery(':review #p0 schema'))), {
    statuses: ['review'],
    priorities: [0],
    labels: [],
    text: 'schema',
    hasTaskFilters: true
  });
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.parseOmniboxQuery(':ready #omnibox filters'))), {
    statuses: ['ready'],
    priorities: [],
    labels: ['omnibox'],
    text: 'filters',
    hasTaskFilters: true
  });
});

test('BENCH-56: buildOmniboxResults supports :blocked, :review, :ready, and #p0 quick filters', () => {
  const ctx = loadOmniboxContext();
  const source = { projects: ctx.projects, tasks: ctx.tasks, documents: ctx.documents, milestones: ctx.milestones };

  const blocked = ctx.buildOmniboxResults(':blocked', source);
  assert.equal(blocked.length, 1);
  assert.equal(blocked[0].code, 'MAP-5');

  const reviews = ctx.buildOmniboxResults(':review', source);
  assert.equal(reviews.length, 1);
  assert.equal(reviews[0].code, 'BENCH-49');

  const ready = ctx.buildOmniboxResults(':ready', source);
  assert.equal(ready.length, 1);
  assert.equal(ready[0].code, 'BENCH-60');

  const p0 = ctx.buildOmniboxResults('#p0', source);
  assert.deepEqual(Array.from(p0, item => item.code), ['BENCH-60', 'MAP-5']);

  const blockedP0 = ctx.buildOmniboxResults(':blocked #p0', source);
  assert.deepEqual(Array.from(blockedP0, item => item.code), ['MAP-5']);
});

test('BENCH-56: empty omnibox displays recently viewed tasks and projects persisted in localStorage', () => {
  const storage = makeStorage();
  const ctx = loadOmniboxContext(storage);

  ctx.recordOmniboxRecent({
    id: 'task:BENCH-49',
    kind: 'Ticket',
    code: 'BENCH-49',
    title: 'Review proposal for schema migration',
    status: 'In review',
    context: 'bench · P1 · In review',
    targetType: 'task',
    targetId: 'BENCH-49'
  });
  ctx.recordOmniboxRecent({
    id: 'project:map',
    kind: 'Project',
    code: 'map',
    title: 'MatchaMap',
    status: 'Project',
    context: 'Matcha discovery',
    targetType: 'project',
    targetId: 'map'
  });

  const saved = JSON.parse(storage.getItem('workbench.omnibox.recent'));
  assert.equal(saved.length, 2);
  assert.equal(saved[0].id, 'project:map');
  assert.equal(saved[1].id, 'task:BENCH-49');

  const emptyResults = ctx.buildOmniboxResults('', {
    projects: ctx.projects,
    tasks: ctx.tasks,
    documents: ctx.documents,
    milestones: ctx.milestones
  });
  assert.equal(emptyResults[0].id, 'project:map');
  assert.equal(emptyResults[0].recent, true);
  assert.match(emptyResults[0].context, /^Recent · /);
  assert.equal(emptyResults[1].id, 'task:BENCH-49');
  assert.equal(emptyResults[1].recent, true);
  assert.match(emptyResults[1].context, /^Recent · /);
  // Ensure recent items are deduplicated from the remainder of the list
  assert.equal(emptyResults.filter(r => r.id === 'project:map').length, 1);
  assert.equal(emptyResults.filter(r => r.id === 'task:BENCH-49').length, 1);
});

test('BENCH-56: keyboard navigation (ArrowDown, ArrowUp, Enter, Escape) and selecting an item updates localStorage', async () => {
  const storage = makeStorage();
  const ctx = loadOmniboxContext(storage);
  const input = ctx.nodes['#omnibox-input'];
  const dialog = ctx.nodes['#omnibox-dialog'];

  ctx.openOmnibox();
  assert.equal(dialog.open, true);
  input.value = '#p0';
  input.dispatch('input');

  assert.equal(ctx.nodes['#omnibox-results'].children.length, 2);
  assert.equal(input.getAttribute('aria-activedescendant'), 'omnibox-option-0');

  // ArrowDown moves selection to second item (MAP-5)
  input.dispatch('keydown', { key: 'ArrowDown', preventDefault() {} });
  assert.equal(input.getAttribute('aria-activedescendant'), 'omnibox-option-1');

  // ArrowUp moves selection back to first item (BENCH-60)
  input.dispatch('keydown', { key: 'ArrowUp', preventDefault() {} });
  assert.equal(input.getAttribute('aria-activedescendant'), 'omnibox-option-0');

  // Enter selects active result, closes dialog, opens task, and persists to localStorage
  input.dispatch('keydown', { key: 'Enter', preventDefault() {} });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(dialog.open, false);
  assert.deepEqual(ctx.openedTasks, ['BENCH-60']);
  const recent = JSON.parse(storage.getItem('workbench.omnibox.recent'));
  assert.equal(recent[0].targetId, 'BENCH-60');

  // Escape closes the omnibox dialog
  ctx.openOmnibox();
  assert.equal(dialog.open, true);
  input.dispatch('keydown', { key: 'Escape', preventDefault() {} });
  assert.equal(dialog.open, false);
});
