'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const nav = require('../workbench/static/navigation.js');

const rootDir = path.join(__dirname, '..', 'workbench', 'static');
const html = fs.readFileSync(path.join(rootDir, 'index.html'), 'utf8');
const appJs = fs.readFileSync(path.join(rootDir, 'app.js'), 'utf8');
const css = fs.readFileSync(path.join(rootDir, 'style.css'), 'utf8');

test('BENCH-52: navigation.js parses and builds /?view=schedules routes', () => {
  const parsed = nav.parse('http://workbench.local/?view=schedules&project=bench');
  assert.equal(parsed.view, 'schedules');
  assert.equal(parsed.project, 'bench');
  assert.equal(nav.build({ view: 'schedules', project: 'bench' }), '/?view=schedules&project=bench');
});

test('BENCH-52: index.html includes Schedules view button and schedule-editor dialog', () => {
  assert.match(html, /id="schedules-view"[^>]*>Schedules<\/button>/);
  assert.match(html, /<dialog id="schedule-editor"><form id="schedule-form">/);
  assert.match(html, /id="schedule-project"/);
  assert.match(html, /id="schedule-recurrence-kind"/);
  assert.match(html, /id="schedule-daily-field"/);
  assert.match(html, /id="schedule-interval-field"/);
  assert.match(html, /id="schedule-cron-field"/);
});

test('BENCH-52: app.js renders schedule rows, recurrence countdown, and Pause/Resume, Trigger now, and Edit actions', () => {
  assert.match(appJs, /function renderScheduleList\(\)/);
  assert.match(appJs, /function formatScheduleNextRun\(sched\)/);
  assert.match(appJs, /function editSchedule\(sched=null\)/);
  assert.match(appJs, /schedule-toggle-btn/);
  assert.match(appJs, /schedule-trigger-btn/);
  assert.match(appJs, /schedule-edit-btn/);
  assert.match(appJs, /\/schedules\/'\+encodeURIComponent\(sched\.id\)\+'\/trigger'/);
});

test('BENCH-52: style.css defines desktop and mobile responsive styles for schedules', () => {
  assert.match(css, /\.schedule-row\{/);
  assert.match(css, /\.schedule-actions\{/);
  assert.match(css, /@media\(max-width:720px\)\{\.schedule-row\{flex-direction:column/);
});
