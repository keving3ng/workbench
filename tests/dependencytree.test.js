'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const tree = require('../workbench/static/dependencytree.js');

const open = (id, depends = [], extra = {}) => ({ id, title: 'Title ' + id, status: 'ready', priority: 2, depends_on: depends, blocked_by: depends, ...extra });
const states = (ids, state) => Object.fromEntries(ids.map(id => [id, { state, flags: [] }]));
const shape = node => {
  if (node.repeat) return [node.id, 'repeat'];
  if (node.loop) return [node.id, 'loop'];
  return [node.id, node.children.map(shape)];
};

test('BENCH-246: the tree shows each shared descendant once and stops at a loop', () => {
  const shared = [open('S'), open('B', ['S']), open('C', ['S', 'B']), open('D', ['C'])];
  const sharedTree = tree.forest(shared, { member_states: states(['S', 'B', 'C', 'D'], 'waiting_on_dependencies') });
  assert.deepEqual(sharedTree.roots.map(shape), [['S', [['B', [['C', [['D', []]]]]], ['C', 'repeat']]]]);
  assert.deepEqual([sharedTree.roots[0].affected, sharedTree.roots[0].shared], [3, true]);
  const looped = [open('A', ['B']), open('B', ['A']), open('C', ['A'])];
  const loopTree = tree.forest(looped, { member_states: states(['A', 'B', 'C'], 'blocked'), cycles: ['A', 'B'] });
  assert.deepEqual(loopTree.roots.map(shape), [['A', [['B', [['A', 'loop']]], ['C', []]]]]);
});

test('BENCH-246: finished prerequisites are told apart from a ticket that can start', () => {
  const tasks = [
    { ...open('X'), status: 'done' },
    open('Y', ['X'], { status: 'blocked', blocked_by: [], dependencies_resolved: true, blocker: { reason: 'Vendor reply' } }),
    open('Z', ['X'], { blocked_by: [] }),
    open('W', ['Z'])
  ];
  const member = state => ({ state, flags: [] });
  const summary = { member_states: { Y: member('blocked'), Z: member('executable'), W: member('waiting_on_dependencies') } };
  const cases = [['Y', 'cleared'], ['Z', 'eligible'], ['W', 'waiting']];
  for (const [id, readiness] of cases) assert.equal(tree.focus(tasks, summary, id).readiness, readiness, id);
  assert.deepEqual(tree.focus(tasks, summary, 'Y').blockers.map(b => [b.id, b.open]), [['X', false]]);
});

test('BENCH-246: outside, hidden and missing blockers show no title they lack and never count as milestone work', () => {
  const tasks = [open('M-1', ['OUT-1']), open('M-2', ['SECRET-9']), open('M-4', ['M-1'])];
  const missing = id => ({ status: 'blocked', blocked_by: [], blocker: { resolution: { task_id: id } } });
  tasks.push(open('M-3', [], missing('gone-1')), open('M-5', [], missing('GONE-2')));
  const summary = {
    member_states: {
      'M-1': { state: 'waiting_on_dependencies', flags: ['external_dependency'] },
      'M-2': { state: 'waiting_on_dependencies', flags: ['external_dependency'] },
      'M-3': { state: 'unknown', flags: ['missing_dependency'] },
      'M-4': { state: 'waiting_on_dependencies', flags: ['dependencies'] },
      'M-5': { state: 'unknown', flags: ['missing_dependency'] }
    },
    external_blockers: [{ id: 'OUT-1', title: 'Open the port', status: 'ready', blocks: ['M-1'] }],
    missing: ['GONE-1', 'GONE-2']
  };
  const roots = tree.forest(tasks, summary).roots.map(node => [node.id, node.kind, node.title, node.counted, node.affected]);
  assert.deepEqual(roots, [
    ['OUT-1', 'outside', 'Open the port', false, 2],
    ['GONE-1', 'unavailable', null, false, 1],
    ['GONE-2', 'unavailable', null, false, 1],
    ['SECRET-9', 'outside', null, false, 1]
  ]);
});

test('BENCH-246: audit fixture AGENTCONFIG-53 holds up BULLPEN-269 and its 18 successors; BULLPEN-270 also needs BULLPEN-264', () => {
  const successors = Array.from({ length: 18 }, (_, index) => 'BULLPEN-' + (270 + index));
  const tasks = [
    open('BULLPEN-264'),
    open('BULLPEN-269', ['AGENTCONFIG-53']),
    ...successors.map(id => open(id, id === 'BULLPEN-270' ? ['BULLPEN-264', 'BULLPEN-269'] : ['BULLPEN-269']))
  ];
  const summary = {
    member_states: { 'BULLPEN-264': { state: 'executable', flags: [] } },
    external_blockers: [{ id: 'AGENTCONFIG-53', title: 'Agent config', status: 'ready', blocks: ['BULLPEN-269'] }]
  };
  const found = tree.forest(tasks, summary);
  assert.deepEqual(found.roots.map(node => [node.id, node.affected]), [['AGENTCONFIG-53', 19], ['BULLPEN-264', 1]]);
  const middle = found.roots[0].children[0];
  assert.deepEqual([middle.id, middle.affected, middle.children.length, middle.shared], ['BULLPEN-269', 18, 18, true]);
  assert.equal(found.roots[1].children[0].repeat, true);
  assert.deepEqual(tree.focus(tasks, summary, 'BULLPEN-270').blockers.map(b => b.id), ['BULLPEN-264', 'BULLPEN-269']);
  assert.deepEqual(found.blockers.map(b => b.id), ['AGENTCONFIG-53', 'BULLPEN-269', 'BULLPEN-264']);
});
