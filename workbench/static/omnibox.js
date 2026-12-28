'use strict';
(function (root) {
  const RECENT_KEY = 'workbench.omnibox.recent';
  const RECENT_MAX = 10;
  const RESULT_MAX = 30;
  const FILTER_PAGE_SIZE = 500;
  const SEARCH_DELAY_MS = 140;
  const views = [
    ['tasks', 'Tasks', 'All tasks across projects'],
    ['reviews', 'Review queue', 'Human review inbox'],
    ['milestones', 'Milestones', 'Larger project outcomes'],
    ['schedules', 'Schedules', 'Recurring and scheduled task templates'],
    ['stats', 'Stats', 'Workspace metrics and distribution breakdowns'],
    ['documents', 'Documents & reviews', 'Proposals, research, decisions, and docs'],
    ['memories', 'Memories', 'Durable project context'],
    ['artifacts', 'Artifacts', 'Saved project files and outputs'],
    ['audit', 'Audit log', 'Agent dispatches and task outcomes']
  ];
  const statusAliases = {
    blocked: 'blocked',
    review: 'review',
    reviews: 'review',
    in_review: 'review',
    attention: 'review',
    ready: 'ready',
    in_progress: 'in_progress',
    active: 'in_progress',
    claimed: 'in_progress',
    needs_spec: 'needs_spec',
    backlog: 'needs_spec',
    done: 'done',
    completed: 'done',
    cancelled: 'cancelled',
    canceled: 'cancelled',
    wont_do: 'cancelled'
  };
  const targetKinds = { project: 'Project', task: 'Ticket', document: 'Document', milestone: 'Milestone' };
  const RECENT_PREFIX = /^Recent\s*·\s*/i;

  function kindOf(item) {
    return item.kind || targetKinds[item.targetType] || 'View';
  }

  function loadRecent(storage) {
    try {
      if (!storage || typeof storage.getItem !== 'function') return [];
      const raw = storage.getItem(RECENT_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      const valid = parsed.filter(item => item && typeof item === 'object' && item.targetType && item.targetId && item.title);
      return valid.slice(0, RECENT_MAX).map(item => ({
        id: item.id || `${item.targetType}:${item.targetId}`,
        kind: kindOf(item),
        code: item.code || item.targetId,
        title: item.title,
        status: item.status || '',
        context: item.context || '',
        targetType: item.targetType,
        targetId: item.targetId,
        visitedAt: Number(item.visitedAt) || 0
      }));
    } catch {
      return [];
    }
  }

  function recordRecent(item, storage) {
    try {
      if (!item || !item.targetType || !item.targetId) return [];
      const normalized = {
        id: item.id || `${item.targetType}:${item.targetId}`,
        kind: kindOf(item),
        code: item.code || item.targetId,
        title: item.title || item.targetId,
        status: item.status || '',
        context: String(item.context || '').replace(RECENT_PREFIX, ''),
        targetType: item.targetType,
        targetId: item.targetId,
        visitedAt: Number.isFinite(item.visitedAt) ? item.visitedAt : Date.now()
      };
      const others = loadRecent(storage).filter(entry => entry.id !== normalized.id);
      const next = [normalized, ...others].slice(0, RECENT_MAX);
      if (storage && typeof storage.setItem === 'function') storage.setItem(RECENT_KEY, JSON.stringify(next));
      return next;
    } catch {
      return [];
    }
  }

  function addOnce(list, value) {
    if (!list.includes(value)) list.push(value);
  }

  function parseQuery(rawQuery) {
    const tokens = String(rawQuery || '').trim().split(/\s+/).filter(Boolean);
    const statuses = [];
    const priorities = [];
    const labels = [];
    const textParts = [];
    for (const token of tokens) {
      const lower = token.toLowerCase();
      const status = lower.startsWith(':') && lower.length > 1 ? statusAliases[lower.slice(1)] : null;
      if (status) {
        addOnce(statuses, status);
        continue;
      }
      if (lower.startsWith('#') && lower.length > 1) {
        const tag = lower.slice(1);
        if (/^p[0-3]$/.test(tag)) addOnce(priorities, Number(tag.slice(1)));
        else addOnce(labels, tag);
        continue;
      }
      textParts.push(lower);
    }
    const hasTaskFilters = Boolean(statuses.length || priorities.length || labels.length);
    return { statuses, priorities, labels, text: textParts.join(' '), hasTaskFilters };
  }

  function mergeUniqueById(...lists) {
    const seen = new Set();
    const merged = [];
    for (const list of lists) {
      for (const item of (list || [])) {
        if (!item?.id || seen.has(item.id)) continue;
        seen.add(item.id);
        merged.push(item);
      }
    }
    return merged;
  }

  function scoreMatch(q, code, title, ...extra) {
    if (!q) return 1;
    const lcCode = (code || '').toLowerCase();
    const lcTitle = (title || '').toLowerCase();
    if (lcCode === q) return 0;
    if (lcCode.startsWith(q)) return 1;
    if (lcTitle.startsWith(q)) return 2;
    if (lcCode.includes(q) || lcTitle.includes(q)) return 3;
    if (extra.some(text => (text || '').toLowerCase().includes(q))) return 4;
    return -1;
  }

  function byScore(a, b) {
    return a.score - b.score || a.order - b.order || a.code.localeCompare(b.code);
  }

  function taskPassesFilters(task, parsed) {
    if (parsed.statuses.length && !parsed.statuses.includes(task.status)) return false;
    if (parsed.priorities.length && !parsed.priorities.includes(Number(task.priority))) return false;
    const taskLabels = (task.labels || []).map(label => String(label).toLowerCase());
    return parsed.labels.every(label => taskLabels.includes(label));
  }

  function taskMatches(tasks, parsed, labels) {
    const matches = [];
    tasks.forEach(task => {
      if (!taskPassesFilters(task, parsed)) return;
      const statusLabel = task.status === 'cancelled' ? labels.cancellationLabel(task) : (labels.names[task.status] || task.status);
      const extra = [task.description, (task.labels || []).join(' '), task.project_id, statusLabel, task.cancellation?.reason];
      const score = scoreMatch(parsed.text, task.id, task.title, ...extra);
      if (score < 0) return;
      const priority = labels.priorities[task.priority] || 'P2';
      matches.push({
        score,
        order: parsed.hasTaskFilters ? (task.priority ?? 2) : (parsed.text ? 0 : 1),
        priority: task.priority ?? 2,
        id: 'task:' + task.id,
        kind: 'Ticket',
        code: task.id,
        title: task.title,
        status: statusLabel,
        context: `${task.project_id} · ${priority} · ${statusLabel}`,
        targetType: 'task',
        targetId: task.id
      });
    });
    return matches;
  }

  function projectMatches(projects, q) {
    const matches = [];
    projects.forEach(project => {
      const score = scoreMatch(q, project.id, project.name, project.description, project.repo_url);
      if (score < 0) return;
      matches.push({
        score,
        order: q ? 1 : 0,
        id: 'project:' + project.id,
        kind: 'Project',
        code: project.id,
        title: project.name,
        status: 'Project',
        context: project.description || project.repo_url || 'Project workspace',
        targetType: 'project',
        targetId: project.id
      });
    });
    return matches;
  }

  function documentMatches(documents, q, labels) {
    const matches = [];
    documents.forEach(doc => {
      const statusLabel = labels.documentStates[doc.status] || doc.status;
      const score = scoreMatch(q, doc.id, doc.title, doc.task_id, doc.project_id, doc.kind, statusLabel);
      if (score < 0) return;
      matches.push({
        score,
        order: 2,
        id: 'document:' + doc.id,
        kind: 'Document',
        code: doc.id,
        title: doc.title,
        status: statusLabel,
        context: `${doc.task_id || doc.project_id} · ${doc.kind || 'document'} · r${doc.revision}`,
        targetType: 'document',
        targetId: doc.id
      });
    });
    return matches;
  }

  function milestoneMatches(milestones, q, labels) {
    const matches = [];
    milestones.forEach(milestone => {
      const statusLabel = labels.milestoneNames[milestone.status] || milestone.status;
      const extra = [milestone.description, milestone.outcome, milestone.project_id, statusLabel];
      const score = scoreMatch(q, milestone.id, milestone.title, ...extra);
      if (score < 0) return;
      const progress = milestone.progress ? ` · ${milestone.progress.done}/${milestone.progress.work_items} done` : '';
      matches.push({
        score,
        order: 3,
        id: 'milestone:' + milestone.id,
        kind: 'Milestone',
        code: milestone.id,
        title: milestone.title,
        status: statusLabel,
        context: `${milestone.project_id || 'Workspace initiative'} · ${statusLabel}${progress}`,
        targetType: 'milestone',
        targetId: milestone.id
      });
    });
    return matches;
  }

  function viewMatches(q) {
    const matches = [];
    views.forEach(([key, label, description]) => {
      const score = scoreMatch(q, key, label, description);
      if (score < 0) return;
      matches.push({
        score,
        order: 4,
        id: 'view:' + key,
        kind: 'View',
        code: 'View',
        title: label,
        status: 'Jump',
        context: description,
        targetType: 'view',
        targetId: key
      });
    });
    return matches;
  }

  function withRecentFirst(matches, recentItems) {
    const byId = new Map(matches.map(item => [item.id, item]));
    const recentMatches = [];
    const seenRecent = new Set();
    recentItems.forEach((recent, index) => {
      const id = recent.id || `${recent.targetType}:${recent.targetId}`;
      if (!id || seenRecent.has(id)) return;
      seenRecent.add(id);
      const base = byId.get(id) || recent;
      const baseContext = String(base.context || '').replace(RECENT_PREFIX, '');
      const context = baseContext ? `Recent · ${baseContext}` : 'Recent';
      recentMatches.push({ ...base, id, score: -1, order: index, recent: true, context });
    });
    const rest = matches.filter(item => !seenRecent.has(item.id));
    return [...recentMatches, ...rest].slice(0, RESULT_MAX);
  }

  function buildResults(query, source, labels, storage) {
    const parsed = parseQuery(query);
    const q = parsed.text;
    const matches = taskMatches(source.tasks || [], parsed, labels);
    if (parsed.hasTaskFilters) return matches.sort(byScore).slice(0, RESULT_MAX);
    matches.push(
      ...projectMatches(source.projects || [], q),
      ...documentMatches(source.documents || [], q, labels),
      ...milestoneMatches(source.milestones || [], q, labels),
      ...viewMatches(q)
    );
    matches.sort(byScore);
    if (q) return matches.slice(0, RESULT_MAX);
    const recentItems = Array.isArray(source.recent) ? source.recent : loadRecent(source.storage || storage);
    if (!recentItems.length) return matches.slice(0, RESULT_MAX);
    return withRecentFirst(matches, recentItems);
  }

  function isMacPlatform(platform) {
    return /Mac|iPhone|iPad|iPod/i.test(platform);
  }

  function scheduleRemoteSearch(pending, run) {
    clearTimeout(pending);
    return setTimeout(run, SEARCH_DELAY_MS);
  }

  function mount(deps) {
    const { $, el, labels } = deps;
    const state = { invoker: null, navigating: false, index: 0, results: [], remoteTasks: [], remoteDocs: [], timer: null, sequence: 0 };

    function buildOmniboxResults(query, source = {}) {
      return buildResults(query, source, labels, deps.storage);
    }

    function recordOmniboxRecent(item, storage = deps.storage) {
      return recordRecent(item, storage);
    }

    function isOmniboxShortcut(event, platform) {
      const blocked = !event || event.defaultPrevented || event.altKey || event.shiftKey || event.isComposing;
      if (blocked || (event.metaKey && event.ctrlKey)) return false;
      if ((event.key || '').toLowerCase() !== 'k') return false;
      if ($('#workspace')?.hidden) return false;
      const target = event.target;
      const tag = target?.tagName?.toUpperCase();
      if (tag === 'SELECT') return false;
      if (!isMacPlatform(platform ?? deps.platform())) return Boolean(event.ctrlKey || event.metaKey);
      if (event.metaKey) return true;
      const editing = tag === 'INPUT' || tag === 'TEXTAREA' || target?.isContentEditable;
      if (event.ctrlKey && editing) return false;
      return Boolean(event.ctrlKey);
    }

    function resultOption(item, index) {
      const active = index === state.index;
      const option = el('button', undefined, 'omnibox-item' + (active ? ' active' : '') + (item.recent ? ' recent' : ''));
      option.type = 'button';
      option.id = 'omnibox-option-' + index;
      option.setAttribute('role', 'option');
      option.setAttribute('aria-selected', String(active));
      option.setAttribute('aria-label', `${item.kind}: ${item.code} ${item.title} (${item.context})`);
      const left = el('span', undefined, 'omnibox-item-main');
      left.append(el('span', item.kind, 'omnibox-kind ' + item.targetType), el('span', item.code, 'omnibox-code'), el('span', item.title, 'omnibox-title'));
      option.append(left, el('span', item.context, 'omnibox-context'));
      option.onclick = () => selectOmniboxItem(item);
      return option;
    }

    function renderNoResults(list, input) {
      input.removeAttribute('aria-activedescendant');
      const none = el('div', undefined, 'omnibox-empty');
      const hint = 'Try a ticket ID (like BENCH-28), quick filter (:blocked, :review, :ready, #p0), project key, or document title.';
      none.append(el('p', 'No matching tickets, projects, documents, or milestones.'), el('p', hint, 'muted'));
      list.append(none);
    }

    function renderOmniboxResults() {
      const list = $('#omnibox-results');
      const input = $('#omnibox-input');
      if (!list || !input) return;
      list.replaceChildren();
      const source = deps.sources();
      state.results = buildOmniboxResults(input.value || '', {
        projects: source.projects,
        tasks: mergeUniqueById(source.tasks, state.remoteTasks),
        documents: mergeUniqueById(source.documents, state.remoteDocs),
        milestones: source.milestones
      });
      if (!state.results.length) {
        renderNoResults(list, input);
        return;
      }
      state.index = Math.max(0, Math.min(state.index, state.results.length - 1));
      state.results.forEach((item, index) => list.append(resultOption(item, index)));
      input.setAttribute('aria-activedescendant', 'omnibox-option-' + state.index);
      $('#omnibox-option-' + state.index)?.scrollIntoView?.({ block: 'nearest' });
    }

    async function selectOmniboxItem(item) {
      if (!item) return;
      recordOmniboxRecent(item);
      state.navigating = true;
      $('#omnibox-dialog')?.close();
      if (item.targetType === 'task') await deps.openTask(item.targetId);
      else if (item.targetType === 'document') await deps.openDocument(item.targetId);
      else if (item.targetType === 'milestone') await deps.openMilestone(item.targetId);
      else if (item.targetType === 'project') await deps.openProject(item.targetId);
      else if (item.targetType === 'view') deps.navigateView(item.targetId);
    }

    function showStatus(status, message) {
      status.textContent = message;
      status.hidden = !message;
    }

    function preloadRemote(dialog, status) {
      const sequence = ++state.sequence;
      const requests = [deps.api('/tasks?status=all&limit=100'), deps.api('/documents?limit=100')];
      Promise.all(requests).then(([taskPage, documentPage]) => {
        if (sequence !== state.sequence) return;
        state.remoteTasks = taskPage.items || [];
        state.remoteDocs = documentPage.items || [];
        if (dialog.open) renderOmniboxResults();
      }).catch(error => {
        if (sequence !== state.sequence) return;
        showStatus(status, error.message || 'Search failed');
      });
    }

    function openOmnibox(invoker = deps.document.activeElement) {
      const dialog = $('#omnibox-dialog');
      const input = $('#omnibox-input');
      const status = $('#omnibox-status');
      if (!dialog || !input) return;
      if (!dialog.open) {
        state.invoker = invoker;
        state.navigating = false;
        dialog.showModal();
      }
      input.value = '';
      state.index = 0;
      state.remoteTasks = [];
      state.remoteDocs = [];
      showStatus(status, '');
      renderOmniboxResults();
      input.focus();
      input.select?.();
      preloadRemote(dialog, status);
    }

    async function everyPage(params) {
      const found = [];
      for (;;) {
        params.set('offset', String(found.length));
        const page = (await deps.api('/tasks?' + params)).items || [];
        found.push(...page);
        if (page.length < FILTER_PAGE_SIZE) return found;
      }
    }

    function filteredTasks(parsed) {
      const statuses = parsed.statuses.length ? parsed.statuses : ['all'];
      const priorities = parsed.priorities.length ? parsed.priorities : [null];
      const searches = statuses.flatMap(status => priorities.map(priority => {
        const params = new URLSearchParams({ status, limit: String(FILTER_PAGE_SIZE) });
        if (priority !== null) params.set('priority', String(priority));
        if (parsed.labels.length) params.set('label', parsed.labels[0]);
        if (parsed.text) params.set('q', parsed.text);
        return everyPage(params);
      }));
      return Promise.all(searches).then(pages => ({ items: pages.flat() }));
    }

    function textTasks(text) {
      const params = new URLSearchParams({ status: 'all', limit: '50' });
      if (text) params.set('q', text);
      return deps.api('/tasks?' + params);
    }

    async function searchRemote(parsed, raw, status) {
      const sequence = ++state.sequence;
      showStatus(status, 'Searching…');
      try {
        const requests = [parsed.hasTaskFilters ? filteredTasks(parsed) : textTasks(parsed.text)];
        if (!parsed.hasTaskFilters) requests.push(deps.api('/documents?' + new URLSearchParams({ q: parsed.text || raw, limit: '15' })));
        const [taskPage, documentPage] = await Promise.all(requests);
        if (sequence !== state.sequence) return;
        state.remoteTasks = mergeUniqueById(taskPage.items || [], state.remoteTasks);
        if (documentPage) state.remoteDocs = mergeUniqueById(documentPage.items || [], state.remoteDocs);
        showStatus(status, '');
        if ($('#omnibox-dialog')?.open) renderOmniboxResults();
      } catch (error) {
        if (sequence !== state.sequence) return;
        showStatus(status, error.message || 'Search failed');
      }
    }

    function onInput() {
      state.index = 0;
      renderOmniboxResults();
      clearTimeout(state.timer);
      const raw = ($('#omnibox-input').value || '').trim();
      const status = $('#omnibox-status');
      if (!raw) {
        showStatus(status, '');
        return;
      }
      const parsed = parseQuery(raw);
      state.timer = scheduleRemoteSearch(state.timer, () => searchRemote(parsed, raw, status));
    }

    function moveSelection(step) {
      if (!state.results.length) return;
      state.index = (state.index + step + state.results.length) % state.results.length;
      renderOmniboxResults();
    }

    function onKeydown(event) {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        moveSelection(1);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        moveSelection(-1);
      } else if (event.key === 'Enter' && state.results[state.index]) {
        event.preventDefault();
        selectOmniboxItem(state.results[state.index]).catch(error => deps.toast(error.message));
      } else if (event.key === 'Escape') {
        event.preventDefault();
        $('#omnibox-dialog')?.close();
      }
    }

    function onClose() {
      clearTimeout(state.timer);
      const target = state.invoker;
      state.invoker = null;
      if (!state.navigating && target && typeof target.focus === 'function') target.focus();
    }

    function onShortcut(event) {
      if (!isOmniboxShortcut(event)) return;
      event.preventDefault();
      const dialog = $('#omnibox-dialog');
      if (dialog?.open) dialog.close();
      else openOmnibox(deps.document.activeElement);
    }

    $('#omnibox-trigger')?.addEventListener('click', event => openOmnibox(event.currentTarget));
    $('#omnibox-input')?.addEventListener('input', onInput);
    $('#omnibox-input')?.addEventListener('keydown', onKeydown);
    $('#omnibox-dialog')?.addEventListener('close', onClose);
    deps.window.addEventListener('keydown', onShortcut);

    return { parseOmniboxQuery: parseQuery, buildOmniboxResults, recordOmniboxRecent, isOmniboxShortcut, openOmnibox };
  }

  const api = { mount, parseQuery, recordRecent };
  root.WorkbenchOmnibox = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
