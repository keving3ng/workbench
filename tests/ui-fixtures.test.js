'use strict';
const test = require('node:test'), assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const ReviewCard = require('../workbench/static/reviewcard.js');
const Layout = require('../workbench/static/reviewlayout.js');
const ReviewText = require('../workbench/static/reviewtext.js');
const Labels = require('../workbench/static/labels.js');

const fixture = name => JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'api', name), 'utf8'));

class Node {
  constructor(tag, text) { this.tag = tag; this.textContent = text === undefined ? '' : text; this.children = []; this.attrs = {}; this.className = ''; }
  append(...nodes) { this.children.push(...nodes); }
  setAttribute(name, value) { this.attrs[name] = value; }
  get classList() { const node = this; return { add: c => { node.className += ' ' + c; }, contains: c => node.className.split(' ').includes(c), toggle: () => {} }; }
}
const el = (tag, text, className) => { const node = new Node(tag, text); if (className) node.className = className; return node; };
const flatten = node => [node, ...node.children.flatMap(flatten)];
const textOf = nodes => nodes.flatMap(flatten).map(node => node.textContent).join('|');

function renderCards(groups, filter) {
  const entries = ReviewCard.buildEntries(groups, filter);
  const collapsible = ReviewText.create({ el }).collapsible;
  const card = ReviewCard.create({
    el, layout: Layout, collapsible, time: () => 'then', workTypes: Labels.workTypes,
    markdown: text => el('article', text), decisionForm: () => el('form', 'decision'),
    openTask: () => {}, openDocument: () => {}, selectDocument: () => false, submitDraft: () => {}, loadContent: () => {},
  });
  return entries.map(entry => card.cardContents(entry));
}

test('BENCH-107: every review queue entry from the real /api/reviews payload renders a card', () => {
  const payload = fixture('reviews.json');
  const cards = renderCards(payload.items, 'all');
  assert.ok(cards.length >= 3 && cards.every(nodes => nodes.length > 0), 'a task, a document and a draft-bearing task');
  const late = { ...payload.items.find(item => item.task), drafts: [], documents: [], other_drafts: [{ title: 'Late', created_by: 'writer' }] };
  assert.match(textOf(renderCards([late], 'tasks').flat()), /not part of this approval.*Late · writer/s);
  const revised = { ...payload.items.find(item => item.documents.length).documents[0], newer_draft: 7 };
  assert.match(textOf(renderCards([{ ...late, documents: [revised] }], 'documents').flat()), /revision 7\. This decision covers revision 1 only/);
  const text = cards.map(textOf).join('||');
  assert.match(text, /Task review · App/, 'project name comes from the item, not from item.task.project');
  assert.match(text, /Proposal review · App/);
  assert.match(text, /Submit for review: A lesson/);
});

test('BENCH-107: a task whose approval would be refused is listed as waiting, not as a queue entry', () => {
  const payload = fixture('reviews.json');
  assert.equal(payload.waiting.length, 1);
  assert.match(payload.waiting[0].reason, /subticket/);
  assert.ok(!ReviewCard.buildEntries(payload.items, 'all').some(entry => entry.key === payload.waiting[0].task.id));
});

test('BENCH-107: every task in the real /api/tasks payload renders a row', () => {
  const Row = require('../workbench/static/taskrow.js');
  const Blockers = require('../workbench/static/blockers.js'), Recovery = require('../workbench/static/recovery.js');
  const document = { createElement: tag => el(tag), createTextNode: text => el('#text', text) };
  const { taskRow } = Row.create({
    document, el, labels: Labels, blockers: Blockers, recovery: Recovery, dot: () => el('span'), date: () => 'today', time: () => 'now',
    openTask: () => {}, taskHref: id => '/?task=' + id, isDoneTab: () => false, findProject: () => null,
  });
  const payload = fixture('tasks.json');
  assert.ok(payload.items.length >= 4);
  payload.items.forEach(task => assert.match(textOf([taskRow(task)]), new RegExp(task.id)));
});

test('BENCH-236: the ticket page names the work category, where it came from and what is missing', () => {
  const task = fixture('task.json');
  assert.equal(task.effective_category.source, 'fallback');
  assert.match(Labels.categoryNote(task), /^Product \(nothing set, so the default\)\. .*set no work category/);
  const fromMilestone = { effective_category: { category: 'factory', source: 'milestone', source_id: 'I-M3', issues: [] } };
  assert.equal(Labels.categoryNote(fromMilestone), 'Factory (from I-M3)');
});
