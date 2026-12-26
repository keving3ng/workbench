const test = require('node:test'), assert = require('node:assert/strict');
const fs = require('node:fs');
const roadmap = require('../workbench/static/roadmap.js');

test('standalone pages have no inline script or style, which the CSP blocks, and the server serves their assets', () => {
  const server = fs.readFileSync('workbench/server.py', 'utf8');
  for (const page of ['asks', 'roadmap', 'switch-labels']) {
    const html = fs.readFileSync(`workbench/static/${page}.html`, 'utf8');
    for (const inline of [/<script(?![^>]*\bsrc=)/, /<style[\s>]/, /\sstyle="/]) assert.doesNotMatch(html, inline);
    const assets = [...html.matchAll(/(?:href|src)="\/([\w.-]+\.(?:css|js))"/g)].map(match => match[1]);
    assert.ok(assets.includes(`${page}.js`) && assets.includes(`${page}.css`), page);
    for (const name of assets) assert.ok(server.includes(`'/${name}': '${name}'`), name);
  }
});

test('BENCH-331: the roadmap flags overdue and late milestones and never shows a date it cannot forecast', () => {
  for (const [target_date, overdue, state, date, late, expected] of [
    ['2027-01-03', false, 'ok', '2027-01-02', false, ['3 Jan', '2 open, 1 blocked', '2 Jan']],
    ['2027-01-03', false, 'ok', '2027-01-09', true, ['3 Jan', '2 open, 1 blocked', '9 Jan, after the due date (late)']],
    ['2035-01-01', false, 'ok', null, false, ['1 Jan 2035', '2 open, 1 blocked', 'More than a year out']],
    ['2026-12-20', true, 'paused', null, false, ['20 Dec, overdue (late)', '2 open, 1 blocked', 'Paused']]
  ]) {
    const facts = roadmap.factsOf({ target_date, overdue, open_tickets: 2, blocked_tickets: 1, forecast: { state, date, late } }, '2026-12-25');
    assert.deepEqual(facts.map(fact => fact.text + (fact.late ? ' (late)' : '')), expected);
  }
});
