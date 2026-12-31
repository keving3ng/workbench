const test = require('node:test');
const assert = require('node:assert/strict');
const S = require('../workbench/static/blockedsections.js');

class Node {
  constructor(tag, text, className) {
    this.tagName = tag;
    this.textContent = text || '';
    this.className = className || '';
    this.children = [];
    this.dataset = {};
  }
  append(...nodes) { this.children.push(...nodes); }
}
const text = node => [node.textContent, ...node.children.map(text)].join(' ');
const blocker = (cause, owner, extra = {}) => ({ cause, resolution: { owner, task_id: '', user_action: '', ...extra } });
const now = 1_800_000_000;
const fixtures = [
  { id: 'A-1', expect: 'you', blocker: blocker('custom', 'user', { user_action: 'Approve the domain' }) },
  { id: 'A-2', expect: 'you', blocker: blocker('user_input', 'agent') },
  { id: 'A-3', expect: 'check', blocker: blocker('verification', 'agent') },
  { id: 'A-4', expect: 'ticket', blocker: blocker('dependency', 'agent', { task_id: 'B-1' }),
    prerequisites: [{ id: 'B-1', title: 'Build API', status: 'in_progress' }] },
  { id: 'A-5', expect: 'ticket', blocker: blocker('dependency', 'agent'), blocked_by: ['B-2'],
    prerequisites: [{ id: 'B-2', title: 'Schema', status: 'done' }] },
  { id: 'A-6', expect: 'outside', blocker: blocker('external_system', 'agent') },
  { id: 'A-7', expect: 'outside', blocker: blocker('resource', 'external_party') },
  { id: 'A-8', expect: 'outside', blocker: blocker('dependency', 'dependency_owner') },
  { id: 'A-9', expect: 'other', blocker: blocker('missing_information', 'agent') },
  { id: 'A-10', expect: 'other' },
  { id: 'A-11', expect: 'repeat', blocker: { ...blocker('custom', 'agent'), keeps_coming_back: true } },
  { id: 'A-12', expect: 'release', blocker: blocker('verification', 'agent'), waits_for_release: true },
].map(task => ({ status: 'blocked', title: task.id, updated_at: now, ...task }));

test('BENCH-149: each blocked ticket lands in exactly one section, in page order, empty sections hidden', () => {
  for (const task of fixtures) {
    assert.equal(S.sectionKey(task), task.expect, task.id);
  }
  const groups = S.group(fixtures);
  assert.deepEqual(groups.map(g => g.key), ['you', 'repeat', 'check', 'ticket', 'outside', 'other', 'release']);
  assert.equal(groups.reduce((sum, g) => sum + g.tasks.length, 0), fixtures.length);
  assert.deepEqual(S.group(fixtures.filter(t => t.expect === 'check')).map(g => g.key), ['check']);
});

test('BENCH-149: rows show the user action, linked tickets, a done-prerequisite flag and a stale marker', () => {
  const tasks = fixtures.map(task => (['A-9', 'A-12'].includes(task.id) ? { ...task, updated_at: now - 8 * 86400 } : task));
  const deps = {
    el: (tag, value, className) => new Node(tag, value, className),
    dot: state => new Node('span', '', 'status-dot ' + state),
    names: { in_progress: 'In progress', done: 'Done' },
    taskRow: task => new Node('button', task.id, 'task-row'),
    nowSeconds: now,
  };
  const nodes = S.render(deps, tasks);
  const headings = nodes.filter(n => n.className.includes('blocked-section'));
  assert.deepEqual(headings.map(h => h.children.at(-1).textContent), ['2', '1', '1', '2', '3', '2', '1']);
  const rows = Object.fromEntries(nodes.filter(n => n.className === 'blocked-row').map(n => [n.children[0].textContent, text(n)]));
  assert.match(rows['A-1'], /You need to: Approve the domain/);
  assert.match(rows['A-4'], /Waiting on B-1 · Build API · In progress/);
  assert.doesNotMatch(rows['A-4'], /should be unblocked/);
  assert.match(rows['A-5'], /B-2 · Schema · Done .*should be unblocked/);
  assert.match(rows['A-9'], /Stale/);
  assert.doesNotMatch(rows['A-1'], /Stale/);
  assert.doesNotMatch(rows['A-12'], /Stale/, 'BENCH-441: finished work waiting for a release is not stuck');
});

test('BENCH-159: probably-finished entries name the matched rule and link its evidence', () => {
  const deps = { el: (tag, value, className) => new Node(tag, value, className), dot: () => new Node('span'), names: { ready: 'Ready' } };
  assert.deepEqual(S.renderFinished(deps, []), []);
  const nodes = S.renderFinished(deps, [{ id: 'A-1', title: 'Ship', status: 'ready', evidence: [
    { rule: 'healthy_delivery', commit_sha: 'abc1234def', branch: 'main', release_id: 'r9', live_url: 'https://app.example' },
    { rule: 'document_approved', document_id: 'DOC-3', title: 'Plan', revision: 2 },
    { rule: 'subtasks_done', subtask_ids: ['A-2', 'A-3'] },
  ] }]);
  assert.equal(nodes[0].dataset.section, 'finished');
  const lines = nodes[1].children.filter(n => n.dataset.rule);
  assert.deepEqual(lines.map(line => line.children[0].textContent), ['Healthy delivery', 'Document approved', 'All subtasks done']);
  const hrefs = lines.map(line => line.children.filter(n => n.href).map(n => n.href));
  assert.deepEqual(hrefs, [['https://app.example'], ['/?view=documents&document_status=all#DOC-3'], ['#A-2', '#A-3']]);
  assert.match(text(lines[0]), /commit abc1234 on main release r9/);
});
