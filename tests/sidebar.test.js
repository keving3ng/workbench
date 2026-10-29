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

test('BENCH-44: replaces add-project button with sort icon button in PROJECTS heading', () => {
  const html = fs.readFileSync('workbench/static/index.html', 'utf8');
  assert.doesNotMatch(html, /id="add-project"/);
  assert.doesNotMatch(html, /class="project-sort-label"/);
  assert.doesNotMatch(html, /<select id="project-sort"/);

  // Projects heading has right-aligned sort button
  assert.match(html, /<div class="sidebar-heading"><span>PROJECTS<\/span><button id="project-sort"[^>]*>.*?<\/button><\/div>/);
});

test('BENCH-44: style.css cleans up obsolete project-sort-label rules and styles #project-sort', () => {
  const css = fs.readFileSync('workbench/static/style.css', 'utf8');
  assert.doesNotMatch(css, /\.project-sort-label/);
  assert.match(css, /#project-sort/);
});

test('BENCH-44: app.js wires #project-sort click toggle and removes obsolete add-project handler', () => {
  const js = fs.readFileSync('workbench/static/app.js', 'utf8');
  assert.doesNotMatch(js, /\$\('#add-project'\)\.onclick/);
  assert.doesNotMatch(js, /\$\('#project-sort'\)\.onchange/);
  assert.match(js, /projectSortBtn\.onclick/);
  assert.match(js, /updateProjectSortUI/);
});

test('BENCH-45: app.js defines extended project sort modes and cycling logic', () => {
  const js = fs.readFileSync('workbench/static/app.js', 'utf8');
  // Contains modes: updated, name, name_desc, active, created
  assert.match(js, /key:'updated'/);
  assert.match(js, /key:'name'/);
  assert.match(js, /key:'name_desc'/);
  assert.match(js, /key:'active'/);
  assert.match(js, /key:'created'/);

  // Sorting algorithms handle the modes
  assert.match(js, /projectSort==='name_desc'/);
  assert.match(js, /projectSort==='active'/);
  assert.match(js, /projectSort==='created'/);

  // Age label or active count rendered based on sort
  assert.match(js, /active_tasks\?\?0/);
  assert.match(js, /projectCreatedTimestamp/);
});
