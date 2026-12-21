'use strict';
(function (root) {
  const states = ['needs_spec', 'ready', 'in_progress', 'waiting_for_results', 'blocked', 'review', 'done', 'cancelled'];
  const names = {
    needs_spec: 'Needs spec',
    ready: 'Ready',
    in_progress: 'In progress',
    waiting_for_results: 'Waiting for results',
    blocked: 'Blocked',
    review: 'In review',
    done: 'Done',
    cancelled: 'Cancelled'
  };
  const cancellationResolutions = {
    wont_do: "Won't do",
    cancelled: 'Cancelled',
    duplicate: 'Duplicate',
    superseded: 'Superseded',
    requester_withdrew: 'Withdrawn'
  };
  const cancellationChoices = [
    ['wont_do', "Won't do — intentionally not pursuing"],
    ['cancelled', 'Cancelled — general cancellation'],
    ['duplicate', 'Duplicate — tracked elsewhere'],
    ['superseded', 'Superseded — replaced by another approach'],
    ['requester_withdrew', 'Withdrawn — no longer requested'],
    ['', 'Unspecified (legacy cancelled)']
  ];
  const workTypes = { planned: 'Planned', experimental: 'Experimental', research: 'Research', proposal: 'Proposal' };
  const workCategories = { product: 'Product', factory: 'Factory', evaluation: 'Evaluation', emergency: 'Emergency' };
  const categorySources = { ticket: 'set on this ticket', milestone: 'from', project: 'default of project', fallback: 'nothing set, so the default' };

  function categoryNote(task) {
    const found = task && task.effective_category;
    if (!found) return '';
    const origin = [categorySources[found.source], found.source === 'ticket' ? '' : found.source_id].filter(Boolean).join(' ');
    return [`${workCategories[found.category]} (${origin})`, ...found.issues.map(issue => issue.message)].join('. ');
  }

  const documentStates = {
    published: 'Published',
    draft: 'Draft',
    in_review: 'Awaiting review',
    approved: 'Approved',
    answered: 'Answered',
    changes_requested: 'Changes requested',
    rejected: 'Rejected'
  };
  const milestoneNames = { planned: 'Planned', active: 'Active', done: 'Done', cancelled: 'Cancelled' };
  const priorities = ['P0', 'P1', 'P2', 'P3'];
  const priorityHelp = ['Exceptional critical or urgent work', 'High priority', 'Normal priority (default)', 'Low priority or deferred'];

  function cancellationLabel(task) {
    if (!task || task.status !== 'cancelled') return names[task?.status] || task?.status || '';
    const resolution = task.cancellation?.resolution;
    return (resolution && cancellationResolutions[resolution]) || 'Cancelled';
  }

  const api = {
    states,
    names,
    cancellationResolutions,
    cancellationChoices,
    cancellationLabel,
    workTypes,
    workCategories,
    categoryNote,
    documentStates,
    milestoneNames,
    priorities,
    priorityHelp
  };
  root.WorkbenchLabels = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
