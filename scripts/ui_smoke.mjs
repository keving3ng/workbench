#!/usr/bin/env node
import { spawn, execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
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
const PORT_BASE = 20000 + Math.floor(Math.random() * 20000);
const LOCAL_PORT = Number(process.env.SMOKE_LOCAL_PORT) || PORT_BASE;
const CHROME_PORT = Number(process.env.SMOKE_CHROME_PORT) || PORT_BASE + 1;
const START_TIMEOUT_MS = 15000;
const LONG_DOCUMENT_REPEATS = 40;
const LONG_LIST_PROJECT = 'zz';
const LONG_LIST_TASKS = 101;
const LONG_NAME_PROJECT = 'longname';
const TABLET_WIDTH = 768;
const PHONE_WIDTH = 390;
const PHONE_FIELD_PX = 16;
const ACTION_WIDTHS = [320, 390, 480, 721, 768, 820, 1024, 1440];
const LONG_COMMAND = 'export MADE_UP_SETTING=' + 'very_long_made_up_name_'.repeat(12);
const LONG_LINK = 'https://example.test/' + 'made_up_segment_'.repeat(16);
const SMOKE_PASSWORD = randomBytes(24).toString('base64url');
const SIGNED_IN_WIDTHS = [320, 721, 768, 845, 1050, 1051, 1180, 1250, 1251, 1440];

const sleep = ms => new Promise(done => setTimeout(done, ms));

function parseArguments(argv) {
  const options = { local: false, url: '', out: 'ui-smoke-report', only: '' };
  for (let index = 0; index < argv.length; index += 1) {
    if (argv[index] === '--local') options.local = true;
    else if (argv[index] === '--out') { index += 1; options.out = argv[index]; }
    else if (argv[index] === '--only') { index += 1; options.only = argv[index]; }
    else options.url = argv[index].replace(/\/$/, '');
  }
  if (!options.url) options.local = true;
  return options;
}

async function waitFor(check, what, timeoutMs = START_TIMEOUT_MS) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const value = await check();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await sleep(200);
  }
  const cause = lastError ? `: last error ${lastError.message}` : '';
  throw new Error(`Timed out waiting for ${what}${cause}`, { cause: lastError ?? undefined });
}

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
    `store.save_project({'id': '${LONG_LIST_PROJECT}', 'name': 'Zz long list', 'locations': {'mac': '/code/zz'}}, 'human')`,
    `store.save_project({'id': '${LONG_NAME_PROJECT}', 'name': 'Sample application with a fairly long name', 'locations': {'mac': '/code/longname'}}, 'human')`,
    `store.create_task({'project_id': '${LONG_NAME_PROJECT}', 'title': 'Made-up task with a long title', 'status': 'ready'}, 'human')`,
    `store.create_task({'project_id': '${LONG_NAME_PROJECT}', 'title': 'Made-up step for Kevin', 'status': 'blocked', 'blocker': {'cause': 'access_environment', 'reason': ${JSON.stringify(LONG_LINK)}, 'resolution': {'owner': 'user', 'action': 'Run it', 'user_action': ${JSON.stringify(`1. ${LONG_COMMAND}\n2. Open the page`)}, 'url': ${JSON.stringify(LONG_LINK)}}}}, 'human')`,
    `asked = store.create_task({'project_id': '${LONG_NAME_PROJECT}', 'title': 'Made-up question for Kevin', 'status': 'ready'}, 'human')`,
    "held = store.claim({}, 'agent-four', asked['id'])",
    `question = store.file_question({'task_id': asked['id'], 'kind': 'hands_on', 'what': ${JSON.stringify(LONG_COMMAND)}, 'why': ${JSON.stringify(LONG_LINK)}, 'recommendation': 'Run it', 'options': [{'label': ${JSON.stringify(LONG_LINK.slice(0, 180))}, 'effect': 'proceed'}, {'label': 'Wait'}]}, 'agent-four', 'token-four', 'claude-smoke', held['claim_token'])`,
    "store.confirm_question(question['id'], {'version': 1, 'decision': 'confirm', 'reason': 'made up'}, 'token-five', 'codex-smoke', 'codex-smoke')",
    `for number in range(${LONG_LIST_TASKS}): store.create_task({'project_id': '${LONG_LIST_PROJECT}', 'title': f'Long list task {number}', 'status': 'ready'}, 'human')`,
  ].join('\n');
  execFileSync('python3', ['-c', script], { stdio: 'inherit' });
}

function smokePasswordHash() {
  const script = `import sys; sys.path.insert(0, ${JSON.stringify(REPO)}); from workbench.auth import hash_password; print(hash_password(sys.argv[1]))`;
  return execFileSync('python3', ['-c', script, SMOKE_PASSWORD], { encoding: 'utf8' }).trim();
}

async function startLocalServer() {
  const directory = mkdtempSync(join(tmpdir(), 'workbench-smoke-'));
  seedLocalDatabase(directory);
  const server = spawn('python3', ['-m', 'workbench'], {
    cwd: REPO, env: { ...process.env, DATA_DIR: directory, PORT: String(LOCAL_PORT), WORKBENCH_ADMIN_PASSWORD_HASH: smokePasswordHash() }, stdio: 'ignore',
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
  await Promise.all([send('Page.enable'), send('Runtime.enable'), send('Log.enable'), send('Network.enable')]);
  const evaluate = async expression => {
    const { result, exceptionDetails } = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
    return result.value;
  };
  return { send, evaluate, problems, close: () => socket.close() };
}

async function visit(page, url, before) {
  page.problems.length = 0;
  await page.send('Page.navigate', { url: 'about:blank' });
  const script = before ? await page.send('Page.addScriptToEvaluateOnNewDocument', { source: before }) : null;
  await page.send('Page.navigate', { url });
  await waitFor(() => page.evaluate("document.readyState === 'complete' && document.querySelector('#page-title')?.textContent.length > 0"), 'the page title');
  await sleep(SETTLE_MS);
  if (script) await page.send('Page.removeScriptToEvaluateOnNewDocument', { identifier: script.identifier });
}

async function reviewExpansionCheck(page) {
  const present = await page.evaluate("Boolean(document.querySelector('.review-expand'))");
  if (!present) return { checked: false, note: 'no long document in this queue' };
  await page.evaluate("document.querySelector('.review-expand').click()");
  const before = await page.evaluate("document.querySelector('.review-expand')?.getAttribute('aria-expanded')");
  await sleep(REFRESH_PERIOD_MS + REFRESH_MARGIN_MS);
  const after = await page.evaluate("document.querySelector('.review-expand')?.getAttribute('aria-expanded')");
  return { checked: true, before, after, ok: before === 'true' && after === 'true' };
}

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

const BLOCKER_ORDER_CHECK = `(() => {
  const dialog = document.querySelector('#task-dialog');
  const panel = dialog?.querySelector('.blocker-panel');
  if (!panel) return { applies: false };
  const sections = [...dialog.querySelectorAll('.detail-section h3')];
  const description = sections.find(heading => heading.textContent === 'Description');
  const before = !description || Boolean(panel.compareDocumentPosition(description) & Node.DOCUMENT_POSITION_FOLLOWING);
  return { applies: true, ok: before };
})()`;

const FILTER_MENU_BOUNDS_CHECK = `(() => {
  const root = document.documentElement;
  const width = root.clientWidth;
  const menus = [['#work-type-trigger', '#work-type-menu'], ['#milestone-trigger', '#milestone-menu']].map(([trigger, menu]) => {
    document.querySelector(trigger)?.click();
    const box = document.querySelector(menu)?.getBoundingClientRect();
    const result = { menu, left: box?.left, right: box?.right, scrollWidth: root.scrollWidth };
    document.querySelector(trigger)?.click();
    return result;
  });
  return { width, menus, ok: menus.every(entry => entry.left >= 0 && entry.right <= width && entry.scrollWidth <= width) };
})()`;

const pageFitsCheck = width => `(() => {
  const scrollWidth = document.documentElement.scrollWidth;
  return { width: ${width}, scrollWidth, ok: scrollWidth <= ${width} };
})()`;

const resizePage = (page, width) => page.send('Emulation.setDeviceMetricsOverride', { width, height: 1000, deviceScaleFactor: 1, mobile: true });

const SHOW_SIGNED_IN_HEADER = `(() => {
  document.querySelector('#tokens-view-link').hidden = false;
  const button = document.querySelector('#auth-button');
  button.hidden = false;
  button.textContent = 'Sign out';
})()`;

async function fitsAtWidths(page, widths) {
  const wide = [];
  for (const width of widths) {
    await resizePage(page, width);
    const fit = await page.evaluate(pageFitsCheck(width));
    if (!fit.ok) wide.push(fit);
  }
  return { widths, wide, ok: wide.length === 0 };
}

async function signedInHeaderCheck(page) {
  await page.evaluate(SHOW_SIGNED_IN_HEADER);
  return fitsAtWidths(page, SIGNED_IN_WIDTHS);
}

const postJson = (page, path, body) => page.evaluate(`fetch(${JSON.stringify(path)}, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: ${JSON.stringify(JSON.stringify(body))} }).then(response => response.status)`);

function signedInLocally(base) {
  return {
    setUp: async page => {
      await visit(page, base);
      const status = await postJson(page, '/api/auth/login', { password: SMOKE_PASSWORD });
      if (status !== 200) throw new Error(`Local sign-in answered ${status}`);
    },
    tearDown: page => postJson(page, '/api/auth/logout', {}),
  };
}

async function actionStepsFitCheck(page) {
  const fit = await fitsAtWidths(page, ACTION_WIDTHS);
  await page.send('Emulation.clearDeviceMetricsOverride');
  return fit;
}

const PHONE_FIELDS_CHECK = `(async () => {
  const { items } = await api('/documents');
  await openDocument(items[0].id);
  editDocument(currentDocument);
  const fields = [...document.querySelectorAll('dialog[open] :is(select, textarea, input:not([type=checkbox], [type=radio], [type=hidden]))')];
  const small = fields.filter(field => parseFloat(getComputedStyle(field).fontSize) < ${PHONE_FIELD_PX})
    .map(field => field.name || field.getAttribute('aria-label'));
  return { fields: fields.length, small, ok: fields.length > 1 && small.length === 0 };
})()`;

const SEARCH_TERM = 'feature';
const SEARCH_BOX_CHECK = `(() => {
  const shown = document.querySelector('#search').value;
  return { shown, ok: shown === '${SEARCH_TERM}' };
})()`;

const FAIL_UNTIL_RELEASED = `(() => {
  const realFetch = window.fetch;
  window.smokeServerDown = true;
  window.fetch = (...request) => (window.smokeServerDown ? Promise.reject(new TypeError('Failed to fetch')) : realFetch(...request));
})()`;

async function startRecoveryCheck(page) {
  const down = await page.evaluate("document.querySelector('#task-list').textContent.includes('could not load')");
  await page.evaluate('window.smokeServerDown = false');
  await sleep(REFRESH_PERIOD_MS + REFRESH_MARGIN_MS);
  const recovered = await page.evaluate("Boolean(document.querySelector('#task-dialog[open]')) && document.querySelector('#connection-banner').hidden");
  return { down, recovered, ok: down && recovered };
}

const blockScripts = (page, urls) => page.send('Network.setBlockedURLs', { urls });

const bootMessage = page => page.evaluate("document.querySelector('#boot-message').getClientRects().length ? document.querySelector('#boot-message').textContent : ''");

async function scriptRecoveryCheck(page) {
  const message = await bootMessage(page);
  await blockScripts(page, []);
  const opened = "Boolean(document.querySelector('#task-dialog[open]')) && document.querySelector('#boot-message').hidden";
  const recovered = await waitFor(() => page.evaluate(opened), 'the page to reload', REFRESH_PERIOD_MS + SETTLE_MS + REFRESH_MARGIN_MS).catch(() => false);
  return { message, recovered, ok: message.includes('did not load') && recovered };
}

const UNKNOWN_PROJECT_CHECK = `(() => {
  const toastText = document.querySelector('#toast').hidden ? '' : document.querySelector('#toast').textContent;
  const rows = document.querySelectorAll('#projects .nav-item').length;
  const ok = toastText.includes('no project called') && rows > 1 && !location.search.includes('project=') && document.querySelector('#connection-banner').hidden;
  return { toastText, rows, search: location.search, ok };
})()`;

const NO_SCRIPT_CHECK = `(() => {
  const shown = [...document.querySelectorAll('noscript p')].filter(node => node.getClientRects().length).map(node => node.textContent);
  return { shown, ok: shown.some(text => text.includes('needs JavaScript')) };
})()`;

const FOCUS_CHECK = `(async () => {
  const row = document.querySelector('[data-place]');
  const place = row.dataset.place;
  row.focus();
  refresher.remember(null);
  await refresher.tick();
  const kept = !row.isConnected && document.activeElement.dataset.place === place;
  return { place, kept, ok: kept };
})()`;

const LAST_CLICK_CHECK = `(async () => {
  const [first, second] = [...document.querySelectorAll('button[data-place]')].map(row => row.dataset.place);
  const realFetch = window.fetch;
  window.fetch = async (path, options) => {
    if (String(path).includes('/tasks/' + first + '?')) await new Promise(done => setTimeout(done, ${SETTLE_MS}));
    return realFetch(path, options);
  };
  await Promise.all([openTask(first), openTask(second)]);
  window.fetch = realFetch;
  const shown = document.querySelector('#task-dialog').textContent;
  return { first, second, ok: shown.includes(second) && location.hash === '#' + second };
})()`;

const LOST_REPLY_CHECK = `(async () => {
  const realFetch = window.fetch;
  const pause = () => new Promise(done => setTimeout(done, ${SETTLE_MS}));
  const loseNextReply = (needle, method) => {
    window.fetch = async (path, options = {}) => {
      if (!String(path).includes(needle) || options.method !== method) return realFetch(path, options);
      window.fetch = realFetch;
      await realFetch(path, options);
      throw new TypeError('Failed to fetch');
    };
  };
  const title = 'Lost reply check ' + Date.now();
  document.querySelector('#new-task').click();
  const form = document.querySelector('#create-form');
  form.elements.title.value = title;
  loseNextReply('/api/tasks', 'POST');
  form.requestSubmit();
  await pause();
  form.requestSubmit();
  await pause();
  const project = form.elements.project_id.value;
  const listing = await (await realFetch('/api/tasks?compact=true&q=' + encodeURIComponent(title) + '&project_id=' + project)).json();
  const made = listing.items.filter(task => task.title === title);
  const comment = document.querySelector('#comment-body');
  comment.value = title;
  loseNextReply('/comments', 'POST');
  comment.form.requestSubmit();
  await pause();
  document.querySelector('#comment-body').form.requestSubmit();
  await pause();
  const events = made[0] ? (await (await realFetch('/api/tasks/' + made[0].id + '?events=full')).json()).events : [];
  const comments = events.filter(event => event.kind === 'comment' && event.body === title).length;
  return { tickets: made.length, comments, ok: made.length === 1 && comments === 1 };
})()`;

const DIALOG_FOCUS_CHECK = `(async () => {
  const pause = () => new Promise(done => setTimeout(done, ${SETTLE_MS}));
  document.querySelector('#new-task').click();
  const createFocus = document.activeElement.name || document.activeElement.getAttribute('aria-label');
  document.querySelector('#create-dialog').close();
  const search = document.querySelector('#search');
  search.focus();
  const ring = getComputedStyle(search);
  const searchRing = ring.outlineStyle !== 'none' && parseFloat(ring.outlineWidth) >= 2;
  const row = document.querySelector('button[data-place]');
  const ticket = row.dataset.place;
  const comment = await api('/tasks/' + ticket + '/comments', 'POST', { body: 'Smoke reply target' });
  search.blur();
  row.click();
  await pause();
  const dialog = document.querySelector('#task-dialog');
  const shown = [...dialog.querySelectorAll('button,a[href]')].filter(node => node.getClientRects().length);
  const unnamed = shown.filter(node => !(node.getAttribute('aria-label') || node.textContent.trim())).length;
  const replies = [...dialog.querySelectorAll('.reply-link')].map(node => node.getAttribute('aria-label') || '');
  const replyNamed = replies.length > 0 && replies.every(label => /#\\d+/.test(label)) && replies.some(label => label.includes('#' + comment.id));
  dialog.querySelector('[aria-label="Close task"]').click();
  await pause();
  const returned = document.activeElement.dataset?.place === ticket;
  const ok = createFocus === 'title' && searchRing && unnamed === 0 && replyNamed && returned;
  return { createFocus, searchRing, unnamed, replies, ticket, returned, ok };
})()`;

async function dialogFocusCheck(page) {
  await page.send('Page.bringToFront');
  return page.evaluate(DIALOG_FOCUS_CHECK);
}

const LOAD_MORE_LEAK_CHECK = `(async () => {
  const shownOnList = !document.querySelector('#load-more').hidden;
  const leaks = [];
  for (const next of ['reviews', 'actions']) {
    navigateView('tasks');
    await new Promise(done => setTimeout(done, ${SETTLE_MS}));
    navigateView(next);
    await new Promise(done => setTimeout(done, ${SETTLE_MS}));
    if (!document.querySelector('#load-more').hidden) leaks.push(next);
  }
  return { shownOnList, leaks, ok: shownOnList && leaks.length === 0 };
})()`;

const SCRIPT_PROBLEM = /ERR_BLOCKED_BY_CLIENT|Workbench\w* is not defined/;

function recoveryViews(base, found) {
  const project = `${base}/?project=${found.project}`;
  return [
    { name: 'start-while-down', url: `${project}#${found.task}`, before: FAIL_UNTIL_RELEASED, expect: '#connection-banner:not([hidden])', extra: startRecoveryCheck },
    ...['app.js', 'diffview.js', '*.js'].map(script => ({
      name: `script-fails-${script.replace('*.js', 'all')}`, url: `${project}#${found.task}`, expect: '#boot-message', expectedProblem: SCRIPT_PROBLEM,
      setUp: page => blockScripts(page, [`*/${script}`]), tearDown: page => blockScripts(page, []), extra: scriptRecoveryCheck,
    })),
    { name: 'unknown-project', url: `${base}/?project=nosuchproject`, expect: '#toast:not([hidden])', expectedProblem: /status of 404/, extra: page => page.evaluate(UNKNOWN_PROJECT_CHECK) },
    {
      name: 'javascript-off', url: project, expect: 'noscript p', extra: page => page.evaluate(NO_SCRIPT_CHECK),
      setUp: page => page.send('Emulation.setScriptExecutionDisabled', { value: true }), tearDown: page => page.send('Emulation.setScriptExecutionDisabled', { value: false }),
    },
    { name: 'focus-after-refresh', url: project, expect: '[data-place]', extra: page => page.evaluate(FOCUS_CHECK) },
    { name: 'lost-reply-saves-once', url: project, expect: '#new-task', extra: page => page.evaluate(LOST_REPLY_CHECK) },
    { name: 'dialog-focus-and-names', url: project, expect: 'button[data-place]', extra: dialogFocusCheck },
    { name: 'last-click-wins', url: project, expect: 'button[data-place]', extra: page => page.evaluate(LAST_CLICK_CHECK) },
    { name: 'tablet-long-project-fits', url: `${base}/?project=${LONG_NAME_PROJECT}`, width: TABLET_WIDTH, expect: '#project-context:not([hidden])', extra: page => page.evaluate(pageFitsCheck(TABLET_WIDTH)) },
    { name: 'signed-in-header-fits', url: `${base}/?project=${LONG_NAME_PROJECT}`, width: TABLET_WIDTH, expect: '#project-context:not([hidden])', extra: signedInHeaderCheck },
    { name: 'phone-document-fields', url: project, width: PHONE_WIDTH, expect: '#project-context:not([hidden])', extra: page => page.evaluate(PHONE_FIELDS_CHECK) },
    { name: 'load-more-stays-on-list', url: `${base}/?project=${LONG_LIST_PROJECT}`, expect: '#load-more:not([hidden])', extra: page => page.evaluate(LOAD_MORE_LEAK_CHECK), ...signedInLocally(base) },
  ];
}

async function discover(base) {
  const projects = (await (await fetch(base + '/api/projects?compact=true')).json()).items;
  const project = projects.find(entry => entry.active_tasks > 0) || projects[0];
  if (!project) throw new Error('The server has no projects to visit');
  const listing = await (await fetch(`${base}/api/tasks?project_id=${project.id}&limit=1&compact=true`)).json();
  return { project: project.id, task: listing.items[0]?.id || '' };
}

function viewsFor(base, found, local) {
  const views = [
    { name: 'dashboard', url: base + '/', expect: ".stat, .task-row, .empty" },
    { name: 'project', url: `${base}/?project=${found.project}`, expect: '#project-context:not([hidden])', extra: page => page.evaluate(FILTER_MENU_BOUNDS_CHECK) },
    { name: 'search-link', url: `${base}/?project=${found.project}&q=${SEARCH_TERM}`, expect: '#task-list', extra: page => page.evaluate(SEARCH_BOX_CHECK) },
    { name: 'review-queue', url: base + '/?view=reviews', expect: '.review-progress', title: 'Review queue', extra: reviewChecks },
    { name: 'your-actions', url: base + '/?view=actions', expect: '.action-card, .empty', title: 'Needs you', extra: actionStepsFitCheck, ...(local ? signedInLocally(base) : {}) },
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
    if (view.width) await resizePage(page, view.width);
    if (view.setUp) await view.setUp(page);
    await visit(page, view.url, view.before);
    const rendered = await page.evaluate(`Boolean(document.querySelector(${JSON.stringify(view.expect)}))`);
    if (!rendered) record.problems.push(`nothing rendered for selector ${view.expect}`);
    const heading = await page.evaluate("document.querySelector('#page-title')?.textContent || ''");
    if (view.title && !heading.includes(view.title)) record.problems.push(`page title is "${heading}", expected "${view.title}"`);
    if (view.extra) {
      record.extra = await view.extra(page);
      if (record.extra.checked !== false && record.extra.applies !== false && record.extra.ok === false) record.problems.push('extra check failed: ' + JSON.stringify(record.extra));
    }
    record.problems.push(...page.problems.filter(problem => !view.expectedProblem?.test(problem)));
    const shot = await page.send('Page.captureScreenshot', { format: 'png' });
    const file = `${String(index + 1).padStart(2, '0')}-${view.name}.png`;
    writeFileSync(join(outDirectory, file), Buffer.from(shot.data, 'base64'));
    record.screenshot = file;
  } catch (error) {
    record.problems.push(`${error.message}`);
  } finally {
    if (view.tearDown) await view.tearDown(page);
    if (view.width) await page.send('Emulation.clearDeviceMetricsOverride');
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
    const views = [...viewsFor(base, found, Boolean(local)), ...(local ? recoveryViews(base, found) : [])].filter(view => new RegExp(options.only).test(view.name));
    if (!views.length) throw new Error(`No view matches ${options.only}`);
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
