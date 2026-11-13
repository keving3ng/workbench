'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const nav = require('../workbench/static/navigation.js');

test('BENCH-54: navigation.js parses and builds stats view routes with optional project filter', () => {
  const parsed = nav.parse('http://workbench.local/?view=stats&project=bench');
  assert.equal(parsed.view, 'stats');
  assert.equal(parsed.project, 'bench');

  const built = nav.build({ view: 'stats', project: 'bench', status: 'active' });
  assert.equal(built, '/?view=stats&project=bench');

  const globalBuilt = nav.build({ view: 'stats', project: '', status: 'active' });
  assert.equal(globalBuilt, '/?view=stats');
});

test('BENCH-54: index.html adds Stats link in .header-right beside API link', () => {
  const html = fs.readFileSync('workbench/static/index.html', 'utf8');
  assert.match(html, /<a id="stats-view-link" href="\/\?view=stats">Stats<\/a><a href="\/api" target="_blank" rel="noreferrer">API ↗<\/a>/);
});

test('BENCH-54: app.js fetches /api/stats and renders dedicated stats dashboard view', () => {
  const js = fs.readFileSync('workbench/static/app.js', 'utf8');
  assert.match(js, /if\(view==='stats'\)\{const statsQuery=new URLSearchParams\(\);if\(selected\)statsQuery\.set\('project_id',selected\);statsData=await api\('\/stats'/);
  assert.match(js, /function renderStatsDashboard\(\)\{/);
  assert.match(js, /Tasks by status/);
  assert.match(js, /Priority distribution \(P0–P3\)/);
  assert.match(js, /Blocker breakdown by cause/);
  assert.match(js, /Agent & model dispatch breakdown/);
  assert.match(js, /#stats-view-link/);
});

test('BENCH-54: style.css includes responsive stats dashboard grid and progress bar styles', () => {
  const css = fs.readFileSync('workbench/static/style.css', 'utf8');
  assert.match(css, /\.stats-dashboard\{/);
  assert.match(css, /\.stats-summary-grid\{/);
  assert.match(css, /\.stats-panels-grid\{/);
  assert.match(css, /\.stats-bar-track\{/);
  assert.match(css, /\.stats-bar-fill\{/);
});
