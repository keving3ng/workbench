'use strict';
const test = require('node:test'), assert = require('node:assert/strict');
const Layout = require('../workbench/static/reviewlayout.js');
const el = (tag, text) => ({ tag, text });
const names = nodes => nodes.map(node => node.text);

test('BENCH-121: review screens read title, decision buttons, acceptance criteria, then the rest', () => {
  const arranged = Layout.arrange({
    header: [el('p', 'kind'), el('h2', 'title')],
    decision: el('form', 'buttons'),
    acceptance: Layout.acceptanceSection(el, 'criteria'),
    rest: [el('div', 'result'), el('div', 'description')]
  });
  assert.deepEqual(names(arranged), ['kind', 'title', 'buttons', 'Acceptance criteria', 'criteria', 'result', 'description']);
});

test('BENCH-121: no acceptance section when the item has no acceptance criteria', () => {
  assert.deepEqual(Layout.acceptanceSection(el, ''), []);
  assert.deepEqual(Layout.acceptanceSection(el, undefined), []);
});

test('BENCH-122: review page lists the queue and open item above the auto-done section', () => {
  const page = Layout.arrangePage({ queue: el('nav', 'queue'), card: el('article', 'card'), autoDone: el('section', 'auto-done') });
  assert.deepEqual(names(page), ['queue', 'card', 'auto-done']);
  assert.deepEqual(names(Layout.arrangePage({ autoDone: el('section', 'auto-done') })), ['auto-done']);
  assert.deepEqual(names(Layout.arrangePage({ queue: el('nav', 'queue'), card: el('article', 'card'), autoDone: null })), ['queue', 'card']);
  assert.deepEqual(names(Layout.arrangePage({ queue: el('nav', 'queue'), card: el('article', 'card'), waiting: el('details', 'waiting'), autoDone: el('section', 'auto-done') })), ['queue', 'card', 'waiting', 'auto-done']);
});
