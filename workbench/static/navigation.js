'use strict';
(function (root) {
  const views = new Set([
    'tasks', 'milestones', 'boardroom', 'schedules', 'documents', 'memories', 'artifacts', 'audit', 'reviews', 'actions', 'stats', 'tokens'
  ]);
  const statuses = new Set([
    'active', 'all', 'attention', 'needs_spec', 'ready', 'in_progress', 'waiting_for_results', 'blocked', 'review', 'done',
    'cancelled'
  ]);
  const workTypes = ['planned', 'experimental', 'research', 'proposal'];

  function canonicalStatus(status) {
    if (status === 'backlog') return 'needs_spec';
    return status === 'attention' ? 'review' : status;
  }

  function decodeOrKeep(fragment) {
    try {
      return decodeURIComponent(fragment);
    } catch {
      return fragment;
    }
  }

  function linkFilters(query, view) {
    const milestone = query.get('milestone') || '';
    const workType = query.get('work_type') || '';
    const dropped = [];
    if (view === 'tasks' && milestone && !isMilestone(milestone)) dropped.push({ name: 'milestone', value: milestone });
    if (workType && !workTypes.includes(workType)) dropped.push({ name: 'work type', value: workType });
    return {
      milestone: isMilestone(milestone) ? milestone : '',
      workType: workTypes.includes(workType) ? workType : '',
      ...(dropped.length ? { droppedFilters: dropped } : {})
    };
  }

  function droppedNote(droppedFilters) {
    const missing = droppedFilters.map(({ name, value }) => `There is no ${name} called “${value}”.`);
    return [...missing, 'Choose another filter to see the list.'].join(' ');
  }

  function parse(urlLike) {
    const url = new URL(urlLike, 'http://workbench.local');
    const query = url.searchParams;
    const requestedView = query.get('view');
    const view = views.has(requestedView) ? requestedView : 'tasks';
    const requestedStatus = canonicalStatus(query.get('status'));
    const hash = decodeOrKeep(url.hash.slice(1));
    return {
      view,
      project: query.get('project') || '',
      status: statuses.has(requestedStatus) ? requestedStatus : 'active',
      sort: ['name', 'updated', 'name_desc', 'active', 'created'].includes(query.get('sort')) ? query.get('sort') : null,
      taskSort: ['task','priority','agent','updated','completed'].includes(query.get('task_sort')) ? query.get('task_sort') : '',
      taskDirection: ['asc','desc'].includes(query.get('task_order')) ? query.get('task_order') : '',
      ...linkFilters(query, view),
      query: query.get('q') || '',
      documentStatus: ['in_review', 'draft', 'published', 'approved', 'answered', 'changes_requested', 'rejected', 'all'].includes(query.get('document_status')) ? query.get('document_status') : 'in_review',
      documentRevision: /^[1-9]\d*$/.test(query.get('revision') || '') ? Number(query.get('revision')) : null,
      ...(requestedView === 'audit' ? { auditType: ['dispatch','activity','claim','release','created','status','completed','review','delivery','slate','schedule'].includes(query.get('audit_type')) ? query.get('audit_type') : '' } : {}),
      ...(requestedView === 'reviews' ? {
        reviewFilter: ['all', 'tasks', 'documents'].includes(query.get('review_filter')) ? query.get('review_filter') : 'all',
        reviewIndex: /^\d+$/.test(query.get('review_index') || '') ? Number(query.get('review_index')) : 0,
        reviewKey: query.get('review_item') || ''
      } : {}),
      ...milestonePage(query, requestedView, hash),
      ...milestoneList(query, requestedView),
      resource: hash.includes('/') ? '' : hash
    };
  }

  function isMilestone(id) {
    return /-M\d+$/i.test(id || '');
  }

  function milestonePage(query, requestedView, hash) {
    if (requestedView !== 'milestones') return {};
    const page = (query.get('milestone_page') || (isMilestone(hash) ? hash : '')).toUpperCase();
    if (!isMilestone(page)) return {};
    const tab = ['tickets', 'dependencies', 'analytics'].includes(query.get('milestone_tab')) ? query.get('milestone_tab') : 'overview';
    const filters = { query: query.get('ticket_q') || '', project: query.get('ticket_project') || '', state: query.get('ticket_state') || '' };
    const dependencyFocus = tab === 'dependencies' ? (query.get('dep_focus') || '').toUpperCase() : '';
    const dependencyFrom = dependencyFocus && query.get('dep_from') === 'tickets' ? 'tickets' : '';
    const keepsFilters = tab === 'tickets' || dependencyFrom === 'tickets';
    const ticketFilters = keepsFilters ? filters : { query: '', project: '', state: '' };
    return { milestonePage: page, milestoneTab: tab, ticketFilters, dependencyFocus, dependencyFrom };
  }

  const LIST_FILTERS = [
    ['scope', 'milestone_scope', ['workspace', 'project']],
    ['lifecycle', 'milestone_lifecycle', ['planned', 'active', 'done', 'cancelled']],
    ['attention', 'milestone_attention', ['you', 'stuck', 'startable', 'unclear']]
  ];

  function milestoneList(query, requestedView) {
    if (requestedView !== 'milestones') return {};
    const filters = {};
    for (const [key, name, allowed] of LIST_FILTERS) filters[key] = allowed.includes(query.get(name)) ? query.get(name) : '';
    return { milestoneListFilters: filters };
  }

  function setMilestoneList(query, state) {
    if (state.view !== 'milestones') return;
    const filters = state.milestoneListFilters || {};
    for (const [key, name] of LIST_FILTERS) {
      if (filters[key]) query.set(name, filters[key]);
    }
  }

  function setMilestonePage(query, state) {
    if (state.view !== 'milestones' || !state.milestonePage) return '';
    if (state.resource && state.resource !== state.milestonePage) query.set('milestone_page', state.milestonePage);
    if (state.milestoneTab && state.milestoneTab !== 'overview') query.set('milestone_tab', state.milestoneTab);
    const focus = state.milestoneTab === 'dependencies' ? state.dependencyFocus || '' : '';
    const fromTickets = Boolean(focus) && state.dependencyFrom === 'tickets';
    if (focus) query.set('dep_focus', focus);
    if (fromTickets) query.set('dep_from', 'tickets');
    const filters = state.milestoneTab === 'tickets' || fromTickets ? state.ticketFilters || {} : {};
    if (filters.query) query.set('ticket_q', filters.query);
    if (filters.project) query.set('ticket_project', filters.project);
    if (filters.state) query.set('ticket_state', filters.state);
    return state.resource || state.milestonePage;
  }

  function build(state, pathname = '/') {
    const query = new URLSearchParams();
    if (state.view && state.view !== 'tasks') query.set('view', state.view);
    if (state.project) query.set('project', state.project);
    if (state.status && state.status !== 'active') query.set('status', state.status);
    if (state.sort && state.sort !== 'updated') query.set('sort', state.sort);
    if (state.taskSort) query.set('task_sort', state.taskSort);
    if (state.taskSort && state.taskDirection) query.set('task_order', state.taskDirection);
    if (state.milestone) query.set('milestone', state.milestone);
    if (state.workType) query.set('work_type', state.workType);
    if (state.query) query.set('q', state.query);
    if (state.documentStatus && state.documentStatus !== 'in_review') query.set('document_status', state.documentStatus);
    if (state.view === 'audit' && state.auditType) query.set('audit_type', state.auditType);
    if (state.view === 'reviews' && state.reviewFilter && state.reviewFilter !== 'all') query.set('review_filter', state.reviewFilter);
    if (state.view === 'reviews' && state.reviewIndex > 0) query.set('review_index', String(state.reviewIndex));
    if (state.view === 'reviews' && state.reviewKey) query.set('review_item', state.reviewKey);
    if (state.resource?.startsWith('DOC-') && state.documentRevision) query.set('revision', String(state.documentRevision));
    setMilestoneList(query, state);
    const hash = setMilestonePage(query, state) || state.resource;
    const search = query.toString();
    return `${pathname}${search ? `?${search}` : ''}${hash ? `#${encodeURIComponent(hash)}` : ''}`;
  }

  function commit(history, state, mode = 'push', pathname = '/') {
    if (mode !== 'push' && mode !== 'replace') throw new TypeError('History mode must be push or replace.');
    history[`${mode}State`]({ workbenchResource: Boolean(state.resource) }, '', build(state, pathname));
  }

  function opensAtList(urlLike, navigationType = 'navigate') {
    if (navigationType !== 'navigate') return false;
    const route = parse(urlLike);
    return route.view === 'tasks' && !route.resource && new URL(urlLike, 'http://workbench.local').searchParams.has('status');
  }

  function homeTab(urlLike, navigationType, stored) {
    if (opensAtList(urlLike, navigationType) || parse(urlLike).droppedFilters) return 'tasks';
    return stored === 'tasks' ? 'tasks' : 'stats';
  }

  function pageTab(project, homeChoice, projectChoices) {
    if (!project) return homeChoice;
    return projectChoices[project] === 'stats' ? 'stats' : 'tasks';
  }

  function unknownProject(project, error, projects) {
    if (!project || error.status !== 404 || !projects.length) return false;
    return !projects.some(known => known.id === project);
  }

  const api = { parse, build, commit, opensAtList, homeTab, pageTab, isMilestone, droppedNote, unknownProject };
  root.WorkbenchNavigation = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
