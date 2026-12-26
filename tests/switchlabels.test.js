const test = require('node:test'), assert = require('node:assert/strict');
const { Node, flushPromises } = require('./dom_stub.js');
const { show } = require('../workbench/static/switch-labels.js');

test('BULLPEN-544: the switch page leaves the kept tickets unticked and changes only ticked ones, after one confirmation', async () => {
  const tickets = [
    { id: 'OPENVBALL-3', title: 'a', version: 4, labels: ['human-only', 'roadmap'] },
    { id: 'OPENVBALL-126', title: 'b', version: 2, labels: ['human-only'] }
  ];
  for (const [signedIn, agrees, expected] of [
    [false, true, []],
    [true, false, []],
    [true, true, [['/tasks/OPENVBALL-3', { version: 4, labels: ['roadmap', 'no-bullpen'] }]]]
  ]) {
    const nodes = { status: new Node('p'), tickets: new Node('ul'), switch: new Node('button') };
    const doc = { getElementById: id => nodes[id], createElement: tag => new Node(tag) };
    const patches = [];
    const api = async (path, method, body) => {
      if (path === '/auth/session') return { signed_in: signedIn };
      if (method === 'PATCH') patches.push([path, body]);
      return { items: tickets, next_offset: null };
    };
    await show(doc, api, () => agrees);
    if (signedIn) {
      nodes.switch.click();
      await flushPromises();
    }
    assert.deepEqual(patches, expected, `signed in ${signedIn}, agrees ${agrees}`);
  }
});
