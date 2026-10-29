'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

test('BENCH-46: index.html removes page-eyebrow and page-description from page-heading', () => {
  const html = fs.readFileSync('workbench/static/index.html', 'utf8');
  assert.doesNotMatch(html, /id="page-eyebrow"/);
  assert.doesNotMatch(html, /id="page-description"/);
  assert.match(html, /<div class="page-heading"><h1 id="page-title">Dashboard<span class="title-dot">\.<\/span><\/h1><button id="new-task"/);
});

test('BENCH-46: app.js sets simplified primary heading without writing to eyebrow or description', () => {
  const js = fs.readFileSync('workbench/static/app.js', 'utf8');
  assert.doesNotMatch(js, /\$\('#page-eyebrow'\)\.textContent/);
  assert.doesNotMatch(js, /\$\('#page-description'\)\.textContent/);
  assert.match(js, /titleText=view==='reviews'\?'Review queue':\(project\?\.name\|\|\(view==='milestones'\?'Milestones':view==='artifacts'\?'Artifacts':view==='documents'\?\(docKind==='memory'\?'Project memories':'Documents & reviews'\):'Dashboard'\)\)/);
});

test('BENCH-46: style.css tightens vertical spacing and margins for simplified page-heading', () => {
  const css = fs.readFileSync('workbench/static/style.css', 'utf8');
  assert.match(css, /\.page-heading\{[^}]*margin-bottom:20px/);
  assert.match(css, /\.page-heading h1\{[^}]*margin:0/);
});
