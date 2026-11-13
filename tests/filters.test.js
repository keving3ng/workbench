'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

test('BENCH-48: index.html uses compact icon button dropdown triggers for work type and milestone filters', () => {
  const html = fs.readFileSync('workbench/static/index.html', 'utf8');
  assert.doesNotMatch(html, /<label class="kind-filter">/);
  assert.match(html, /<div class="filter-actions">/);
  assert.match(html, /<button id="work-type-trigger" class="icon-button filter-icon-button" type="button" aria-haspopup="listbox" aria-expanded="false" aria-controls="work-type-menu"/);
  assert.match(html, /<div id="work-type-menu" class="filter-menu" role="listbox"/);
  assert.match(html, /<button id="milestone-trigger" class="icon-button filter-icon-button" type="button" aria-haspopup="listbox" aria-expanded="false" aria-controls="milestone-menu"/);
  assert.match(html, /<div id="milestone-menu" class="filter-menu" role="listbox"/);
});

test('BENCH-48: app.js manages filter dropdown menus, active states, and keyboard/outside dismissal', () => {
  const js = fs.readFileSync('workbench/static/app.js', 'utf8');
  assert.match(js, /function toggleFilterMenu\(triggerId,menuId\)/);
  assert.match(js, /function closeFilterMenus\(exceptId=''\)/);
  assert.match(js, /function bindFilterMenuKeys\(triggerId,menuId\)/);
  assert.match(js, /function updateFilterDropdownUI\(\)/);
  assert.match(js, /wtTrigger\.classList\.toggle\('active',isActive\)/);
  assert.match(js, /msTrigger\.classList\.toggle\('active',isActive\)/);
  assert.match(js, /event\.key==='Escape'/);
  assert.match(js, /event\.key==='ArrowDown'/);
  assert.match(js, /event\.key==='ArrowUp'/);
});

test('BENCH-48: style.css styles .filter-actions, .filter-icon-button, and .filter-menu', () => {
  const css = fs.readFileSync('workbench/static/style.css', 'utf8');
  assert.match(css, /\.filter-actions\{/);
  assert.match(css, /\.filter-icon-button\{/);
  assert.match(css, /\.filter-icon-button\.active\{/);
  assert.match(css, /\.filter-menu\{/);
  assert.match(css, /\.filter-option\{/);
});
