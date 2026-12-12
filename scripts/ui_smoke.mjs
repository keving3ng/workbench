#!/usr/bin/env node
// BENCH-108: drive the real web UI in headless Chrome and keep what it showed as release evidence.
//
//   node scripts/ui_smoke.mjs --local                 seeded temp database on a local server (default)
//   node scripts/ui_smoke.mjs https://host --out dir   an already running server, read-only (GET navigation only)
//
// No packages: Chrome is driven over the DevTools protocol with Node's built-in WebSocket and fetch.
// Each view gets a PNG and an entry in report.json. The exit code is 1 when any view fails; the
// failing view names are printed. Needs Chrome (CHROME_PATH overrides the macOS and Linux defaults).
import { spawn, execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium', '/usr/bin/chromium-browser',
];
const SETTLE_MS = 1500;
const REFRESH_PERIOD_MS = 15000;
const REFRESH_MARGIN_MS = 2500;
const LOCAL_PORT = 8591;
const CHROME_PORT = 9331;
const START_TIMEOUT_MS = 15000;
const LONG_DOCUMENT_REPEATS = 40;

const sleep = ms => new Promise(done => setTimeout(done, ms));

function parseArguments(argv) {
  const options = { local: false, url: '', out: 'ui-smoke-report' };
  for (let index = 0; index < argv.length; index += 1) {
    if (argv[index] === '--local') options.local = true;
    else if (argv[index] === '--out') { index += 1; options.out = argv[index]; }
    else options.url = argv[index].replace(/\/$/, '');
  }
  if (!options.url) options.local = true;
  return options;
}

async function waitFor(check, what, timeoutMs = START_TIMEOUT_MS) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try { const value = await check(); if (value) return value; } catch { /* not ready yet */ }
    await sleep(200);
  }
  throw new Error(`Timed out waiting for ${what}`);
}

// A seeded database with a review item whose document is long enough to collapse.
function seedLocalDatabase(directory) {
  const script = [
    'import sys', `sys.path.insert(0, ${JSON.stringify(REPO)})`,
    'from pathlib import Path', 'from workbench.store import Store', 'from scripts.ui_fixtures import seed',
    `store = Store(Path(${JSON.stringify(directory)}) / 'workbench.db')`, 'seed(store)',
    "task = store.create_task({'project_id': 'app', 'title': 'Long proposal', 'status': 'ready', 'work_type': 'proposal'}, 'human')",
    "claim = store.claim({}, 'agent-three', task['id'])",
    `body = ('A long paragraph of proposal text for the smoke check. ' * 25 + '\\n\\n') * ${LONG_DOCUMENT_REPEATS}`,
    "doc = store.save_document({'task_id': task['id'], 'kind': 'proposal', 'title': 'Long proposal document', 'content': body}, 'agent-three', token=claim['claim_token'])",
    "store.review_document(doc['id'], {'version': doc['version'], 'revision': doc['revision'], 'action': 'submit'}, 'agent-three', claim['claim_token'])",
  ].join('\n');
  execFileSync('python3', ['-c', script], { stdio: 'inherit' });
}

async function startLocalServer() {
  const directory = mkdtempSync(join(tmpdir(), 'workbench-smoke-'));
  seedLocalDatabase(directory);
  const server = spawn('python3', ['-m', 'workbench'], {
    cwd: REPO, env: { ...process.env, DATA_DIR: directory, PORT: String(LOCAL_PORT) }, stdio: 'ignore',
  });
  const base = `http://127.0.0.1:${LOCAL_PORT}`;
  await waitFor(async () => (await fetch(base + '/readyz')).ok, 'the local server');
  return { base, stop: () => server.kill() };
}

function findChrome() {
  const found = [process.env.CHROME_PATH, ...CHROME_CANDIDATES].find(path => path && existsSync(path));
  if (!found) throw new Error('Chrome not found; set CHROME_PATH');
  return found;
}

async function startChrome() {
  const profile = mkdtempSync(join(tmpdir(), 'workbench-chrome-'));
  const args = ['--headless=new', `--remote-debugging-port=${CHROME_PORT}`, `--user-data-dir=${profile}`, '--no-first-run',
    '--window-size=1280,900', '--hide-scrollbars', 'about:blank'];
  const chrome = spawn(findChrome(), args, { stdio: 'ignore' });
  const target = await waitFor(async () => {
    const targets = await (await fetch(`http://127.0.0.1:${CHROME_PORT}/json/list`)).json();
    return targets.find(entry => entry.type === 'page');
  }, 'Chrome');
  return { websocketUrl: target.webSocketDebuggerUrl, stop: () => chrome.kill() };
}

// A minimal DevTools protocol client: request/response by id, plus a feed of page problems.
async function connect(websocketUrl) {
  const socket = new WebSocket(websocketUrl);
  await new Promise((done, fail) => { socket.onopen = done; socket.onerror = () => fail(new Error('DevTools connection failed')); });
  let nextId = 0;
  const waiting = new Map();
  const problems = [];
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.id && waiting.has(message.id)) {
      const { done, fail } = waiting.get(message.id);
      waiting.delete(message.id);
      if (message.error) fail(new Error(`${message.error.message}`)); else done(message.result);
    } else if (message.method === 'Runtime.exceptionThrown') {
      problems.push('uncaught exception: ' + (message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text));
    } else if (message.method === 'Runtime.consoleAPICalled' && message.params.type === 'error') {
      problems.push('console.error: ' + message.params.args.map(arg => arg.value ?? arg.description ?? '').join(' '));
    } else if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') {
      problems.push('log error: ' + message.params.entry.text + ' ' + (message.params.entry.url || ''));
    }
  };
  const send = (method, params = {}) => new Promise((done, fail) => {
    nextId += 1;
    waiting.set(nextId, { done, fail });
    socket.send(JSON.stringify({ id: nextId, method, params }));
  });
  await Promise.all([send('Page.enable'), send('Runtime.enable'), send('Log.enable')]);
  const evaluate = async expression => {
    const { result, exceptionDetails } = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
    return result.value;
  };
  return { send, evaluate, problems, close: () => socket.close() };
}

async function visit(page, url) {
  page.problems.length = 0;
  await page.send('Page.navigate', { url });
  await waitFor(() => page.evaluate("document.readyState === 'complete' && document.querySelector('#page-title')?.textContent.length > 0"), 'the page title');
  await sleep(SETTLE_MS);
}

// The BENCH-97 check: expanded review text must still be expanded after a refresh period.
async function reviewExpansionCheck(page) {
  const present = await page.evaluate("Boolean(document.querySelector('.review-expand'))");
  if (!present) return { checked: false, note: 'no long document in this queue' };
  await page.evaluate("document.querySelector('.review-expand').click()");
  const before = await page.evaluate("document.querySelector('.review-expand')?.getAttribute('aria-expanded')");
  await sleep(REFRESH_PERIOD_MS + REFRESH_MARGIN_MS);
  const after = await page.evaluate("document.querySelector('.review-expand')?.getAttribute('aria-expanded')");
  return { checked: true, before, after, ok: before === 'true' && after === 'true' };
}

// Open every entry in the review queue in turn: each card has to render (BENCH-41 crashed on a task card).
async function reviewWalk(page) {
  const count = await page.evaluate("document.querySelectorAll('.review-queue-item').length");
  const opened = [];
  for (let index = 0; index < count; index += 1) {
    await page.evaluate(`document.querySelectorAll('.review-queue-item')[${index}]?.click()`);
    await sleep(300);
    opened.push(await page.evaluate("document.querySelector('.review-card h2')?.textContent || ''"));
  }
  return { entries: count, opened, ok: opened.every(title => title.length > 0) };
}

async function reviewChecks(page) {
  const expansion = await reviewExpansionCheck(page);
  const walk = await reviewWalk(page);
  return { expansion, walk, ok: (expansion.ok !== false) && walk.ok };
}

// The task modal shows a blocked panel before the description when the task has a blocker.
const BLOCKER_ORDER_CHECK = `(() => {
  const dialog = document.querySelector('#task-dialog');
  const panel = dialog?.querySelector('.blocker-panel');
  if (!panel) return { applies: false };
  const sections = [...dialog.querySelectorAll('.detail-section h3')];
  const description = sections.find(heading => heading.textContent === 'Description');
  const before = !description || Boolean(panel.compareDocumentPosition(description) & Node.DOCUMENT_POSITION_FOLLOWING);
  return { applies: true, ok: before };
})()`;

async function discover(base) {
  const projects = (await (await fetch(base + '/api/projects?compact=true')).json()).items;
  const project = projects.find(entry => entry.active_tasks > 0) || projects[0];
  if (!project) throw new Error('The server has no projects to visit');
  const listing = await (await fetch(`${base}/api/tasks?project_id=${project.id}&limit=1&compact=true`)).json();
  return { project: project.id, task: listing.items[0]?.id || '' };
}

function viewsFor(base, found) {
  const views = [
    { name: 'dashboard', url: base + '/', expect: ".stat, .task-row, .empty" },
    { name: 'project', url: `${base}/?project=${found.project}`, expect: '#project-context:not([hidden])' },
    { name: 'review-queue', url: base + '/?view=reviews', expect: '.review-progress', title: 'Review queue', extra: reviewChecks },
    { name: 'your-actions', url: base + '/?view=actions', expect: '.action-card, .empty', title: 'Your actions' },
    { name: 'audit', url: base + '/?view=audit', expect: '#task-list', title: 'Audit log' },
    { name: 'stats', url: base + '/?view=stats', expect: '#task-list', title: 'Workspace stats' },
  ];
  if (found.task) {
    views.splice(3, 0, { name: 'task-modal', url: `${base}/?project=${found.project}#${found.task}`, expect: '#task-dialog[open]', extra: page => page.evaluate(BLOCKER_ORDER_CHECK) });
  }
  return views;
}

async function runView(page, view, outDirectory, index) {
  const record = { name: view.name, url: view.url, ok: true, problems: [] };
  try {
    await visit(page, view.url);
    const rendered = await page.evaluate(`Boolean(document.querySelector(${JSON.stringify(view.expect)}))`);
    if (!rendered) record.problems.push(`nothing rendered for selector ${view.expect}`);
    const heading = await page.evaluate("document.querySelector('#page-title')?.textContent || ''");
    if (view.title && !heading.includes(view.title)) record.problems.push(`page title is "${heading}", expected "${view.title}"`);
    if (view.extra) {
      record.extra = await view.extra(page);
      if (record.extra.checked !== false && record.extra.applies !== false && record.extra.ok === false) record.problems.push('extra check failed: ' + JSON.stringify(record.extra));
    }
    record.problems.push(...page.problems);
    const shot = await page.send('Page.captureScreenshot', { format: 'png' });
    const file = `${String(index + 1).padStart(2, '0')}-${view.name}.png`;
    writeFileSync(join(outDirectory, file), Buffer.from(shot.data, 'base64'));
    record.screenshot = file;
  } catch (error) {
    record.problems.push(`${error.message}`);
  }
  record.ok = record.problems.length === 0;
  return record;
}

async function main() {
  const options = parseArguments(process.argv.slice(2));
  const outDirectory = resolve(options.out);
  mkdirSync(outDirectory, { recursive: true });
  const local = options.local ? await startLocalServer() : null;
  const base = local ? local.base : options.url;
  const chrome = await startChrome();
  let results = [];
  try {
    const page = await connect(chrome.websocketUrl);
    const found = await discover(base);
    const views = viewsFor(base, found);
    for (const [index, view] of views.entries()) results.push(await runView(page, view, outDirectory, index));
    page.close();
  } finally {
    chrome.stop();
    local?.stop();
  }
  const report = { target: base, mode: options.local ? 'local' : 'read-only', ran_at: new Date().toISOString(), results };
  writeFileSync(join(outDirectory, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  const failed = results.filter(result => !result.ok);
  results.forEach(result => console.log(`${result.ok ? 'ok  ' : 'FAIL'} ${result.name}${result.problems.length ? ': ' + result.problems.join('; ') : ''}`));
  if (failed.length) {
    console.error(`UI smoke failed on: ${failed.map(result => result.name).join(', ')}`);
    process.exit(1);
  }
  console.log(`UI smoke passed: ${results.length} views, report in ${outDirectory}`);
}

main().catch(error => { console.error(error.message); process.exit(1); });
