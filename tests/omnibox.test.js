'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const Omnibox = require('../workbench/static/omnibox.js');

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

function loadOmniboxContext(storage = makeStorage(), api = async () => ({ items: [] })) {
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
  const source = {
    projects: [
      { id: 'bench', name: 'Workbench', description: 'Agent workspace' },
      { id: 'map', name: 'TrailMap', description: 'Trail discovery' }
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
    ]
  };

  const omnibox = Omnibox.mount({
    $: sel => {
      if (nodes[sel]) return nodes[sel];
      if (sel.startsWith('#omnibox-option-')) {
        const id = sel.slice(1);
        return nodes['#omnibox-results'].children.find(c => c.id === id) || null;
      }
      return null;
    },
    el: (tag, text, cls) => {
      const n = new MockNode(tag);
      if (text !== undefined) n.textContent = text;
      if (cls) n.className = cls;
      return n;
    },
    api,
    toast: () => {},
    document: { activeElement: nodes['#omnibox-trigger'] },
    window: new MockNode('window'),
    labels: require('../workbench/static/labels.js'),
    storage,
    platform: () => 'MacIntel',
    sources: () => source,
    openTask: async id => { openedTasks.push(id); },
    openDocument: async id => { openedDocs.push(id); },
    openMilestone: async id => { openedMilestones.push(id); },
    openProject: async () => {},
    navigateView: v => { navigatedViews.push(v); }
  });
  return { ...omnibox, ...source, nodes, openedTasks, openedDocs, openedMilestones, navigatedViews };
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
    title: 'TrailMap',
    status: 'Project',
    context: 'Trail discovery',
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

  input.dispatch('keydown', { key: 'ArrowDown', preventDefault() {} });
  assert.equal(input.getAttribute('aria-activedescendant'), 'omnibox-option-1');

  input.dispatch('keydown', { key: 'ArrowUp', preventDefault() {} });
  assert.equal(input.getAttribute('aria-activedescendant'), 'omnibox-option-0');

  input.dispatch('keydown', { key: 'Enter', preventDefault() {} });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(dialog.open, false);
  assert.deepEqual(ctx.openedTasks, ['BENCH-60']);
  const recent = JSON.parse(storage.getItem('workbench.omnibox.recent'));
  assert.equal(recent[0].targetId, 'BENCH-60');

  ctx.openOmnibox();
  assert.equal(dialog.open, true);
  input.dispatch('keydown', { key: 'Escape', preventDefault() {} });
  assert.equal(dialog.open, false);
});

test('omnibox stale cache: a ticket cancelled after the first open no longer shows under :ready', async () => {
  const settle = () => new Promise(resolve => setTimeout(resolve, 300));
  const remote = { id: 'OTHER-7', project_id: 'other', title: 'Ticket outside the loaded list', priority: 2, labels: [] };
  let status = 'ready';
  const api = async path => {
    if (path.startsWith('/documents')) return { items: [{ id: 'DOC-9', project_id: 'other', title: 'Notes', status: 'draft', revision: 1 }] };
    const wanted = new URLSearchParams(path.split('?')[1]).get('status');
    return { items: wanted === 'all' || wanted === status ? [{ ...remote, status }] : [] };
  };
  const ctx = loadOmniboxContext(makeStorage(), api);
  const input = ctx.nodes['#omnibox-input'];
  ctx.openOmnibox();
  await settle();
  ctx.nodes['#omnibox-dialog'].close();
  status = 'cancelled';
  ctx.openOmnibox();
  input.value = ':ready';
  input.dispatch('input');
  await settle();
  const shown = ctx.nodes['#omnibox-results'].children.map(option => option.getAttribute('aria-label') || '');
  assert.equal(shown.some(label => label.includes('OTHER-7')), false, shown.join('\n'));

  const crowd = Array.from({ length: 600 }, (_, index) => ({ ...remote, id: 'APP-' + index, status: 'in_progress', labels: ['common'] }));
  for (const [query, change] of [['#rare', { labels: ['rare'] }], ['#p3', { priority: 3 }],
    [':ready :review', { status: 'review' }], ['#common #extra', { labels: ['common', 'extra'] }]]) {
    const tasks = [...crowd, { ...crowd[0], id: 'APP-900', ...change }];
    const paged = loadOmniboxContext(makeStorage(), async path => {
      const asked = new URLSearchParams(path.split('?')[1]);
      const found = path.startsWith('/tasks') ? tasks.filter(task => ['all', task.status].includes(asked.get('status'))
        && (!asked.get('label') || task.labels.includes(asked.get('label')))
        && (!asked.get('priority') || String(task.priority) === asked.get('priority'))) : [];
      const offset = Number(asked.get('offset') || 0);
      return { items: found.slice(offset, offset + Number(asked.get('limit'))) };
    });
    paged.openOmnibox();
    paged.nodes['#omnibox-input'].value = query;
    paged.nodes['#omnibox-input'].dispatch('input');
    await settle();
    const listed = paged.nodes['#omnibox-results'].children.map(option => option.getAttribute('aria-label') || '');
    assert.ok(listed.some(label => label.includes('APP-900')), 'BENCH-379 ' + query + ': ' + listed.join(' | '));
  }
});
