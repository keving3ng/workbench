'use strict';
(function (root) {
  const STATES = [
    ['running', 'running'],
    ['executable', 'can start now'],
    ['stale_evidence', 'ready, Bullpen check out of date'],
    ['omitted', 'ready, not checked by Bullpen'],
    ['unsupported', 'ready, Bullpen cannot run'],
    ['waiting_on_dependencies', 'waiting on other tickets'],
    ['blocked', 'blocked'],
    ['awaiting_release', 'waiting for a release'],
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
    check: 'Check',
    clear_preflight: 'Clear what stops Bullpen on',
    start_by_hand: 'Start by hand',
    confirm: 'Wait for a Bullpen check of'
  };
  const CAUSES = {
    scope: 'ticket changed since the check',
    dependency: 'dependencies changed since the check',
    permission: 'permissions changed',
    infrastructure: 'infrastructure changed',
    expired: 'check expired',
    not_checked: 'not checked yet',
    runner_offline: 'not checked, Bullpen is offline',
    held: 'held',
    missing_project: 'Bullpen does not know this project',
    unsupported: 'Bullpen cannot run this kind of ticket',
    other: 'other reason'
  };
  const VERDICTS = { stale: 'Check out of date', omitted: 'Not checked', unsupported: 'Bullpen cannot run it', refused: 'Bullpen cannot start it' };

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
    if (!step && summary.states.awaiting_release) return 'Next: waiting for a release';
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

  function when(seconds) {
    return new Date(seconds * 1000).toLocaleString();
  }

  function ownerName(owner) {
    return owner === 'kevin' ? 'you' : owner;
  }

  function evidenceLine(summary) {
    const found = summary.evidence?.preflight;
    if (!found) return '';
    const checked = Object.values(found.counts || {}).reduce((a, b) => a + b, 0);
    const runner = found.runner || {};
    if (runner.status === 'offline') return `Bullpen checks offline since ${when(runner.last_check_at)}; counts use its last results`;
    if (!checked) return '';
    if (runner.status !== 'online') return 'Bullpen has not checked these tickets yet';
    const last = found.last_check_at ? ` · last result ${when(found.last_check_at)}` : '';
    return `Bullpen checks online${last}`;
  }

  function reasonText(item) {
    const reasons = (item.reasons || []).map(r => r.message || CAUSES[r.code] || r.code);
    if (item.verdict === 'refused' || item.verdict === 'unsupported') return reasons.join('; ') || CAUSES[item.cause] || '';
    return CAUSES[item.cause] || item.cause || '';
  }

  function evidenceNotes(summary) {
    const found = summary.evidence?.preflight;
    if (!found) return [];
    const notes = (found.items || []).map(item => {
      const reason = reasonText(item);
      const checked = item.checked_at ? `checked ${when(item.checked_at)}` : 'never checked';
      return [`${item.id} · ${VERDICTS[item.verdict] || item.verdict}`, reason, `for ${ownerName(item.owner)}`, checked].filter(Boolean).join(' · ');
    });
    if (found.more_items) notes.push(`${count(found.more_items, 'more ticket')} without a current Bullpen check`);
    return notes;
  }

  function lines(summary, full) {
    if (!summary) return [];
    const head = [progressLine(summary), stateLine(summary), kevinLine(summary), nextLine(summary), evidenceLine(summary)];
    return [...head, ...(full ? [...evidenceNotes(summary), ...noteLines(summary)] : [])].filter(Boolean);
  }

  const api = { lines, progressLine, stateLine, nextLine, stateCounts, kevinParts, actionName, evidenceLine, evidenceNotes };
  root.WorkbenchMilestoneSummary = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
