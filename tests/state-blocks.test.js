'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

test('BENCH-49: state blocks are ordered by lifecycle without Active block or captions, and horizontal task tabs are removed', () => {
  const js = fs.readFileSync('workbench/static/app.js', 'utf8');
  assert.match(js, /\[\['All','all','All tasks'\],\['Backlog','backlog','Queued for planning'\],\['Ready','ready','Available for agents'\],\['In progress','in_progress','Work in motion'\],\['Blocked','blocked','Waiting on tasks or prerequisites'\],\['Needs attention \(reviews\)','review','Waiting for your review'\],\['Completed','done','Done'\]\]/);
  assert.doesNotMatch(js, /stat-caption/);
  assert.doesNotMatch(js, /\[\['active','Active'\],\['backlog','Backlog'\]/);
  assert.match(js, /\$\('#tabs'\)\.hidden=view==='tasks'/);
});

test('BENCH-49: style.css configures 7-column grid on desktop and responsive breakpoints on tablet and mobile', () => {
  const css = fs.readFileSync('workbench/static/style.css', 'utf8');
  assert.match(css, /\.stats\{display:grid;grid-template-columns:repeat\(7,minmax\(0,1fr\)\);gap:10px;margin:14px 0 18px\}/);
  assert.match(css, /@media\(max-width:1050px\)\{\.stats\{grid-template-columns:repeat\(4,minmax\(0,1fr\)\);gap:8px\}\}/);
  assert.match(css, /@media\(max-width:720px\)\{\.stats\{grid-template-columns:repeat\(2,minmax\(0,1fr\)\);gap:8px/);
});
