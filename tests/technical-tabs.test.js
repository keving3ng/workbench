'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const rootDir = path.join(__dirname, '..', 'workbench', 'static');
const appJs = fs.readFileSync(path.join(rootDir, 'app.js'), 'utf8');
const css = fs.readFileSync(path.join(rootDir, 'style.css'), 'utf8');

test('BENCH-53: renderDetail separates Overview and Technical details into accessible tab panels', () => {
  assert.match(appJs, /id='detail-tab-overview'/);
  assert.match(appJs, /id='detail-tab-technical'/);
  assert.match(appJs, /id='detail-panel-overview'/);
  assert.match(appJs, /id='detail-panel-technical'/);
  assert.match(appJs, /function switchDetailTab\(nextTab,focusTab=false\)/);
  // Agent lease, delivery receipt, agentExecution, and system metadata are appended to techPanel
  assert.match(appJs, /techPanel\.append\(section\('Agent'/);
  assert.match(appJs, /techPanel\.append\(box\)/);
  assert.match(appJs, /techPanel\.append\(execBox\)/);
  assert.match(appJs, /techPanel\.append\(sysBox\)/);
});

test('BENCH-53: project repository URL and local paths are tucked inside collapsible technical details', () => {
  assert.match(appJs, /el\('summary','Technical details & repository','project-tech-summary'\)/);
  assert.match(appJs, /top\.append\(el\('span','Repository','project-location-machine'\),repo\)/);
  assert.match(appJs, /locations\.append\(top\)/);
});

test('BENCH-53: switchDetailTab updates aria-selected, tabIndex, and hidden state', () => {
  const nodes = {
    '#detail-tab-overview': {
      classList: { active: false, toggle(cls, val) { if (cls === 'active') this.active = val; } },
      attrs: {},
      setAttribute(k, v) { this.attrs[k] = v; },
      tabIndex: 0,
      focused: false,
      focus() { this.focused = true; }
    },
    '#detail-tab-technical': {
      classList: { active: false, toggle(cls, val) { if (cls === 'active') this.active = val; } },
      attrs: {},
      setAttribute(k, v) { this.attrs[k] = v; },
      tabIndex: -1,
      focused: false,
      focus() { this.focused = true; }
    },
    '#detail-panel-overview': { hidden: false },
    '#detail-panel-technical': { hidden: true }
  };
  const context = {
    detailTab: 'overview',
    $: selector => nodes[selector] || null
  };
  vm.createContext(context);
  vm.runInContext(
    appJs.slice(appJs.indexOf('function switchDetailTab('), appJs.indexOf('function renderDetail()')),
    context
  );

  context.switchDetailTab('technical', true);
  assert.equal(context.detailTab, 'technical');
  assert.equal(nodes['#detail-tab-overview'].attrs['aria-selected'], 'false');
  assert.equal(nodes['#detail-tab-technical'].attrs['aria-selected'], 'true');
  assert.equal(nodes['#detail-panel-overview'].hidden, true);
  assert.equal(nodes['#detail-panel-technical'].hidden, false);
  assert.equal(nodes['#detail-tab-technical'].focused, true);

  context.switchDetailTab('overview', false);
  assert.equal(context.detailTab, 'overview');
  assert.equal(nodes['#detail-tab-overview'].attrs['aria-selected'], 'true');
  assert.equal(nodes['#detail-tab-technical'].attrs['aria-selected'], 'false');
  assert.equal(nodes['#detail-panel-overview'].hidden, false);
  assert.equal(nodes['#detail-panel-technical'].hidden, true);
});

test('BENCH-53: style.css styles .detail-tabs, .detail-tab, and .technical-metadata cleanly', () => {
  assert.match(css, /\.detail-tabs\{/);
  assert.match(css, /\.detail-tab\.active\{/);
  assert.match(css, /\.technical-metadata\{/);
});
