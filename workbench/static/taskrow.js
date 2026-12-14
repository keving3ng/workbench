'use strict';
(function (root) {
  const GITHUB_REPO = /github\.com[:/]([^/]+\/[^/.]+)(?:\.git)?$/;

  // deps: document, el, dot, date, time, labels, blockers, recovery,
  // openTask(id), taskHref(id), isDoneTab(), findProject(id).
  function create(deps) {
    const { document, el, labels } = deps;

    function rowLabel(task, statusText) {
      const reason = task.status === 'cancelled' && task.cancellation?.reason ? ' (' + task.cancellation.reason + ')' : '';
      return task.id + ': ' + task.title + ' · ' + statusText + reason;
    }

    function appendCancellation(main, task) {
      const badge = el('span', labels.cancellationLabel(task), 'cancellation-badge ' + (task.cancellation?.resolution || 'cancelled'));
      if (!task.cancellation?.reason) {
        main.append(badge);
        return;
      }
      badge.title = task.cancellation.reason;
      main.append(badge, el('span', task.cancellation.reason, 'cancellation-reason-inline'));
    }

    function mainColumn(task) {
      const workType = task.work_type || 'planned';
      const main = el('span', undefined, 'task-main');
      // BENCH-150: the title comes before the tags so they wrap under it instead of squeezing it.
      main.append(deps.dot(task.status), el('span', task.id, 'ticket-key'), el('span', (task.parent_id ? '↳ ' : '') + task.title, 'task-name'));
      main.append(el('span', labels.workTypes[workType], 'work-type-badge ' + workType));
      if (task.complexity !== null && task.complexity !== undefined) main.append(el('span', `[C: ${task.complexity}]`, 'complexity-badge'));
      if (task.status === 'cancelled') appendCancellation(main, task);
      const stalledBadge = deps.recovery.badge(document, task);
      if (stalledBadge) main.append(stalledBadge);
      const blockerBadges = deps.blockers.badges(document, task, id => deps.openTask(id), { compact: true, buildHref: deps.taskHref });
      if (blockerBadges) main.append(blockerBadges);
      if (task.child_ids?.length) main.append(el('span', `${task.subtask_progress.done}/${task.subtask_progress.work_items}`, 'subtask-count'));
      return main;
    }

    function priorityColumn(task) {
      const name = labels.priorities[task.priority];
      const priority = el('span', (task.priority < 2 ? '▴ ' : '≡ ') + name, 'priority ' + name.toLowerCase());
      priority.title = labels.priorityHelp[task.priority];
      return priority;
    }

    function ownerColumn(task) {
      const assigned = task.claim_owner;
      const expired = assigned && !task.claim_active && task.status === 'in_progress';
      const owner = el('span', undefined, 'owner');
      const text = assigned ? assigned + (expired ? ' · lease expired' : '') : 'Unassigned';
      owner.append(el('span', assigned ? assigned.slice(0, 2).toUpperCase() : '·', 'avatar'), document.createTextNode(text));
      owner.title = assigned || 'Unassigned';
      return owner;
    }

    function stampColumn(task) {
      if (!deps.isDoneTab()) {
        const stamp = el('span', deps.date(task.updated_at), 'updated');
        stamp.title = 'Updated ' + deps.time(task.updated_at);
        return stamp;
      }
      const known = task.completed_at !== null && task.completed_at !== undefined;
      if (known) {
        const stamp = el('span', deps.date(task.completed_at), 'updated');
        stamp.title = 'Completed ' + deps.time(task.completed_at);
        return stamp;
      }
      const stamp = el('span', 'Unknown', 'updated');
      stamp.title = 'Completion date unknown; last updated (' + deps.time(task.updated_at) + ')';
      stamp.append(el('small', 'Updated ' + deps.date(task.updated_at), 'completion-fallback'));
      return stamp;
    }

    function taskRow(task) {
      const review = task.status === 'review';
      const statusText = task.status === 'cancelled' ? labels.cancellationLabel(task) : labels.names[task.status];
      const row = el(review ? 'a' : 'button', undefined, 'task-row');
      row.setAttribute('aria-label', rowLabel(task, statusText));
      if (review) {
        row.href = deps.taskHref(task.id);
        row.target = '_blank';
        row.rel = 'noopener';
      }
      row.append(mainColumn(task), priorityColumn(task), ownerColumn(task), stampColumn(task));
      if (!review) row.onclick = () => deps.openTask(task.id);
      if (!task.delivery_receipt) return row;
      const wrapper = el('div', undefined, 'task-row-with-delivery');
      wrapper.append(row, deliveryPopover(task));
      return wrapper;
    }

    function externalLink(text, href) {
      const link = el('a', text);
      link.href = href;
      link.target = '_blank';
      link.rel = 'noreferrer';
      return link;
    }

    function deliveryPopover(task) {
      const receipt = task.delivery_receipt;
      const details = el('details', undefined, 'delivery-list-popover');
      details.append(el('summary', 'Delivery · ' + receipt.health_status, 'delivery-badge ' + receipt.health_status));
      const content = el('div', undefined, 'delivery-list-content');
      const facts = [['Commit', receipt.commit_sha], ['Branch', receipt.branch], ['Release', receipt.release_id], ['Health', receipt.health_status]];
      facts.filter(([, value]) => value).forEach(([label, value]) => content.append(el('div', label + ': ' + value)));
      const project = task.project || deps.findProject(task.project_id);
      const match = (project?.repo_url || '').match(GITHUB_REPO);
      if (match) {
        const commitUrl = 'https://github.com/' + match[1] + '/commit/' + encodeURIComponent(receipt.commit_sha);
        content.append(externalLink('View commit ↗', commitUrl));
      }
      if (receipt.live_url) content.append(externalLink('Open live release ↗', receipt.live_url));
      details.append(content);
      return details;
    }

    return { taskRow };
  }

  const api = { create };
  root.WorkbenchTaskRow = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
