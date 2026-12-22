'use strict';
(function (root) {
  const PAGE_SIZE = '50';
  const types = [
    ['', 'All activity'],
    ['dispatch', 'Dispatches'],
    ['claim', 'Starts / claims'],
    ['activity', 'Progress (latest per task)'],
    ['release', 'Released claims'],
    ['created', 'Task creations'],
    ['status', 'Status changes'],
    ['completed', 'Completions'],
    ['review', 'Review decisions'],
    ['delivery', 'Deliveries'],
    ['slate', 'Slate announcements'],
    ['schedule', 'Scheduled runs']
  ];
  const documentVerbs = {
    document_approve: 'approved',
    document_answer: 'answered',
    document_reject: 'rejected',
    document_request_changes: 'changes requested'
  };

  function isPlainClick(event) {
    return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey;
  }

  function create(deps) {
    const { $, el, document, labels } = deps;
    const state = { type: '', items: [], before: null };
    const text = value => document.createTextNode(value);

    function reset() {
      state.items = [];
      state.before = null;
    }

    function receive(result) {
      state.items = result.items;
      state.before = result.next_before;
    }

    function query(before = null) {
      const params = new URLSearchParams({ limit: PAGE_SIZE });
      const project = deps.selectedProject();
      if (project) params.set('project_id', project);
      if (state.type) params.set('event_type', state.type);
      if (before) params.set('before', String(before));
      return params;
    }

    async function changeType(value) {
      state.type = value;
      reset();
      await deps.onTypeChange();
      $('#audit-event-type')?.focus();
    }

    function taskLink(taskId) {
      const link = el('a', taskId);
      link.href = '/#' + encodeURIComponent(taskId);
      link.onclick = event => {
        if (!isPlainClick(event)) return;
        event.preventDefault();
        deps.openTask(taskId);
      };
      return link;
    }

    function appendSlateTitle(title, event, meta) {
      const hours = meta.time_budget_hours ? `${meta.time_budget_hours}h` : '3h';
      title.append(text(`${event.actor} announced a ${meta.total_complexity ?? '?'}-point slate (${hours}): `));
      const fallback = event.task_id ? [event.task_id] : [];
      const taskIds = Array.isArray(meta.task_ids) ? meta.task_ids : fallback;
      taskIds.forEach((taskId, index) => {
        if (index > 0) title.append(text(', '));
        title.append(taskLink(taskId));
      });
    }

    function reviewVerb(action) {
      if (action === 'approve') return 'approved';
      if (action === 'reject') return 'rejected';
      return 'requested changes for';
    }

    function statusSentence(event, meta) {
      if (event.kind === 'claim') return ' started';
      if (event.kind === 'release') return ' returned to ready';
      if (event.kind === 'created') return ' created';
      if (event.kind === 'claim_resumed') return ' resumed work';
      if (event.kind === 'claim_recovered') return ' recovered from ' + (meta.old_owner || 'a previous owner');
      if (event.kind === 'claim_transferred') return ' transferred to ' + (meta.new_owner || 'another agent');
      if (meta.status === 'done') {
        if (event.elapsed_seconds === null) return ' completed · duration unavailable';
        return ' completed in ' + deps.duration(event.elapsed_seconds);
      }
      if (event.kind === 'block_expired') return blockExpiredSentence(meta);
      const destination = meta.status || meta.to;
      if (!destination) return ' · ' + event.kind.replaceAll('_', ' ');
      const resolution = meta.cancellation?.resolution;
      const outcome = destination === 'cancelled' && resolution ? ` (${labels.cancellationResolutions[resolution] || resolution})` : '';
      return ' moved to ' + (labels.names[destination] || destination) + outcome;
    }

    function blockExpiredSentence(meta) {
      if (!meta.to) return ' · blocker expired';
      const label = labels.names[meta.to] || meta.to;
      const move = meta.to === 'blocked' ? ' stayed ' : ' moved to ';
      return move + label + ' — blocker expired';
    }

    function entryTitle(event, meta, link) {
      const title = el('div', undefined, 'audit-title');
      if (event.kind === 'dispatch') {
        const phase = meta.phase ? ' for ' + meta.phase : '';
        title.append(text(meta.machine + ' · ' + meta.coordinator + ' dispatched ' + meta.model + phase + ' on '), link);
      } else if (event.kind === 'dispatch_failed') {
        title.append(text(`${meta.coordinator || 'Coordinator'} failed to start `), link, text(meta.reason ? ' · ' + meta.reason : ''));
      } else if (event.kind === 'comment' || event.kind === 'checkpoint') {
        title.append(link, text(` · ${event.kind} by ${event.actor}${meta.summary ? ': ' + meta.summary : ''}`));
      } else if (event.kind === 'slate') {
        appendSlateTitle(title, event, meta);
      } else if (event.kind.startsWith('document_')) {
        title.append(link, text(' · document ' + (meta.document_id || '') + ' ' + (documentVerbs[event.kind] || event.kind)));
      } else if (event.kind === 'review_decided') {
        title.append(link, text(` ${reviewVerb(meta.action)} · moved to ${labels.names[meta.to] || meta.to}`));
      } else if (event.kind === 'task_delivered') {
        const target = meta.live_url ? ' to ' + meta.live_url : '';
        title.append(link, text(` · delivered commit ${meta.commit_sha?.slice(0, 7) || 'commit'}${target}`));
      } else if (event.kind === 'schedule_triggered') {
        const trigger = meta.trigger === 'manual' ? ' (manual)' : ' (scheduled)';
        title.append(text(`Schedule ${meta.schedule_id || 'schedule'} triggered `), link, text(trigger));
      } else {
        title.append(link, text(statusSentence(event, meta)));
      }
      return title;
    }

    function entryNotes(event, meta) {
      const notes = [];
      if (event.kind === 'slate' && meta.rationale) notes.push('Rationale: ' + meta.rationale);
      if (event.kind === 'claim') notes.push('Model and originating machine were not recorded for this start. See any separate dispatch entry.');
      if (meta.effort) notes.push('Reasoning effort: ' + meta.effort);
      if (meta.cancellation?.reason) {
        notes.push(`${labels.cancellationResolutions[meta.cancellation.resolution] || 'Cancelled'}: ${meta.cancellation.reason}`);
      }
      if (event.kind === 'review_decided' && meta.feedback) notes.push(meta.feedback);
      return notes.map(note => el('p', note, 'audit-note'));
    }

    function resultLink(event, link) {
      const result = el('a', 'View result & evidence →');
      result.href = link.href;
      result.onclick = async click => {
        if (!isPlainClick(click)) return;
        click.preventDefault();
        await deps.openTask(event.task_id);
        $('#task-result')?.scrollIntoView({ block: 'start' });
      };
      return result;
    }

    function entry(event) {
      const meta = event.metadata;
      const item = el('li', undefined, 'audit-entry');
      const link = taskLink(event.task_id);
      const stamp = el('time', deps.time(event.created_at));
      stamp.dateTime = new Date(event.created_at * 1000).toISOString();
      const detail = el('div', undefined, 'audit-meta');
      detail.append(stamp, el('span', event.actor), el('span', (event.project_id || 'all') + ' · #' + event.id));
      const taskTitle = event.task_title || (event.kind === 'slate' ? 'Work slate announcement' : '');
      item.append(entryTitle(event, meta, link), el('div', taskTitle, 'audit-task-title'), detail, ...entryNotes(event, meta));
      if (meta.status === 'done') item.append(resultLink(event, link));
      return item;
    }

    function typeControl() {
      const label = el('label', 'Activity type');
      const select = el('select');
      select.id = 'audit-event-type';
      select.setAttribute('aria-label', 'Filter audit activity type');
      for (const [value, name] of types) {
        const option = el('option', name);
        option.value = value;
        select.append(option);
      }
      select.value = state.type;
      select.onchange = () => changeType(select.value).catch(error => deps.toast(error.message));
      label.append(select);
      return label;
    }

    function olderButton() {
      const older = el('button', 'Load older entries', 'secondary');
      older.onclick = async () => {
        older.disabled = true;
        try {
          const sequence = deps.currentSequence();
          const result = await deps.api('/audit?' + query(state.before));
          if (sequence !== deps.currentSequence() || deps.currentView() !== 'audit') return;
          state.items.push(...result.items);
          state.before = result.next_before;
          render();
        } catch (error) {
          deps.toast(error.message);
          older.disabled = false;
        }
      };
      return older;
    }

    function render() {
      const list = $('#task-list');
      list.replaceChildren();
      $('#load-more').hidden = true;
      const controls = el('div', undefined, 'audit-controls');
      const refresh = el('button', 'Refresh log', 'secondary');
      refresh.onclick = () => deps.load(true).catch(error => deps.toast(error.message));
      const hint = 'Newest first · times shown in your timezone. Durations measure the latest recorded claim through completion.';
      controls.append(typeControl(), el('p', hint, 'muted'), refresh);
      list.append(controls);
      if (!state.items.length) {
        const title = state.type ? 'No matching activity' : 'No activity yet';
        const body = state.type ? 'Try another activity type or project.' : 'Dispatches, starts and task outcomes will appear here.';
        list.append(deps.empty(title, body));
        return;
      }
      const entries = el('ol', undefined, 'audit-list');
      state.items.forEach(event => entries.append(entry(event)));
      list.append(entries);
      if (state.before) list.append(olderButton());
    }

    return { state, reset, receive, query, changeType, render };
  }

  const api = { create, types };
  root.WorkbenchAudit = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
