const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

test('BENCH-43: sidebar removes Personal Workspace label and All tasks button', () => {
  const html = fs.readFileSync('workbench/static/index.html', 'utf8');
  assert.doesNotMatch(html, /class="workspace-label"/);
  assert.doesNotMatch(html, /PERSONAL WORKSPACE/);
  assert.doesNotMatch(html, /id="all-projects"/);
  assert.doesNotMatch(html, /id="all-count"/);

  // Aside directly features the Projects list and controls under the brand header
  assert.match(html, /<aside><a class="brand"[^>]*>.*?<\/a><div class="sidebar-heading"><span>PROJECTS<\/span>/);
});

test('BENCH-43: style.css cleans up obsolete all-projects and workspace-label rules', () => {
  const css = fs.readFileSync('workbench/static/style.css', 'utf8');
  assert.doesNotMatch(css, /#all-projects/);
  assert.doesNotMatch(css, /\.workspace-label/);
});

test('BENCH-43: app.js guards #all-projects and #all-count to avoid null errors', () => {
  const js = fs.readFileSync('workbench/static/app.js', 'utf8');
  assert.doesNotMatch(js, /\$\('#all-projects'\)\.classList/);
  assert.doesNotMatch(js, /\$\('#all-count'\)\.textContent/);
  assert.doesNotMatch(js, /\$\('#all-projects'\)\.onclick\s*=/);
});
