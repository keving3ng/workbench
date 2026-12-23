'use strict';
(function (root) {
  const STATES = [
    ['running', 'running'],
    ['executable', 'can start now'],
    ['waiting_on_dependencies', 'waiting on other tickets'],
    ['blocked', 'blocked'],
    ['awaiting_human', 'waiting on you'],
    ['unknown', 'unclear']
  ];
  const ACTIONS = {
    decide: 'Decide',
    act: 'Do',
    break_cycle: 'Break the loop at',
    resolve_external: 'Unblock outside ticket',
    start: 'Start',
    unblock: 'Unblock',
    lift_hold: 'Lift the hold on',
    spec: 'Write the spec for',
    resume_project: 'Resume the project of',
    check: 'Check'
  };

  function progressLine(summary) {
    if (summary.members === 0) return 'No tickets yet';
    const cancelled = summary.cancelled ? ` · ${summary.cancelled} cancelled` : '';
    return `${summary.done}/${summary.counted} done · ${summary.percent}%${cancelled} · ${summary.open} open`;
  }

  function stateCounts(summary) {
    return STATES.filter(([key]) => summary.states[key]).map(([key, label]) => ({ key, count: summary.states[key], text: `${summary.states[key]} ${label}` }));
  }

  function stateLine(summary) {
    const parts = stateCounts(summary).map(part => part.text);
    return parts.length ? parts.join(' · ') : 'Nothing open';
  }

  function actionName(action) {
    return ACTIONS[action] || action;
  }

  function count(n, word) {
    return `${n} ${word}${n === 1 ? '' : 's'}`;
  }

  function kevinParts(summary) {
    const parts = [];
    if (summary.decisions_for_kevin) parts.push(count(summary.decisions_for_kevin, 'decision') + ' for you');
    if (summary.actions_for_kevin) parts.push(count(summary.actions_for_kevin, 'step') + ' for you');
    return parts;
  }

  function kevinLine(summary) {
    return kevinParts(summary).join(' · ');
  }

  function nextLine(summary) {
    const step = summary.next_action;
    if (!step) return summary.open ? 'Next: nothing you can act on yet' : '';
    const unlocks = step.impact ? ` · frees ${step.impact} more` : '';
    return `Next: ${actionName(step.action)} ${step.id} · ${step.title} (P${step.urgency}${unlocks})`;
  }

  function noteLines(summary) {
    const notes = [];
    if (summary.overlapping) notes.push(count(summary.overlapping, 'open ticket') + ' with more than one reason, each counted once');
    if (summary.external_blockers.length) notes.push(`Waiting on outside tickets: ${summary.external_blockers.map(b => b.id).join(', ')}`);
    if (summary.cycles.length) notes.push(`Dependency loop: ${summary.cycles.join(', ')}`);
    if (summary.partial) notes.push(`Partial data${summary.missing.length ? ': missing ' + summary.missing.join(', ') : ''}`);
    if (summary.hidden_actions) notes.push(count(summary.hidden_actions, 'step') + ' hidden in paused projects');
    return notes;
  }

  function lines(summary, full) {
    if (!summary) return [];
    const head = [progressLine(summary), stateLine(summary), kevinLine(summary), nextLine(summary)];
    return [...head, ...(full ? noteLines(summary) : [])].filter(Boolean);
  }

  const api = { lines, progressLine, stateLine, nextLine, stateCounts, kevinParts, actionName };
  root.WorkbenchMilestoneSummary = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
